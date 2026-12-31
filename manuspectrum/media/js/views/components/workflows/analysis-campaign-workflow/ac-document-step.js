/**
 * Analysis campaign workflow, step "Document".
 *
 * The shared Document and Project pickers (`mf-document-picker`, any readable
 * Document, no status card), the image line of the Document and the campaign's
 * dates, operators, place and embargo. The run is created at the first save
 * and moved or updated afterwards. Output: the history value
 * `{run_id, document_id, document_name, project_id}`, read by the next steps as
 * `params.documentStep`. Decisions live in `utils/analysis-campaign/document`.
 *
 * A Document without an image gets one through the panel `ac-document-image`
 * once the run exists for the picked Document.
 *
 * Operators and place are Arches' `resource-instance-select` and the embargo
 * its `simple-switch`; the two dates are native `date` inputs, checked by the
 * campaign's own rule (`datesProblem`).
 */
import ko from "knockout";
import arches from "arches";
import "bindings/select2-query";
import "views/components/simple-switch";
import ResourceInstanceSelectViewModel from "viewmodels/resource-instance-select";
import { createCampaignApi } from "utils/analysis-campaign/api";
import {
    datesProblem,
    formOf,
    loadImageText,
    imageNone,
    optionsOf,
    saveDocument,
} from "utils/analysis-campaign/document";
import { editable, lockOf } from "utils/analysis-campaign/run";
import { createLatest } from "utils/measurement-files/document-step";
import { phase } from "utils/measurement-files/run-state";
import { heldOn } from "utils/measurement-files/step-state";
import { t } from "utils/i18n";
import { imageMegabytes } from "utils/analysis-campaign/document-image";
import { loadReference } from "utils/measurement-files/reference";
import { createDocumentHost } from "views/components/workflows/measurement-files-workflow/document-host";
import "views/components/workflows/analysis-campaign-workflow/ac-document-image";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-document-step.htm";

let instances = 0;

const readFields = (store) =>
    store.memo(store.keys.fields, () => store.api.fields());

const resourcePicker = ({ graphids, multiple, value, locked, placeholder }) => {
    const picker = {};
    ResourceInstanceSelectViewModel.apply(picker, [
        {
            graphids,
            value,
            config: ko.observable({ placeholder }),
            allowInstanceCreation: true,
            displayOntologyTable: false,
            renderContext: "workflow",
            multiple,
            onlyManageResourceIds: true,
            form: { locked },
        },
    ]);
    return picker;
};

const gone = (run) => ["gone", "undone"].includes(phase(run));

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    instances += 1;

    // The campaign form outlives the component: Arches rebuilds it around a save.
    const held = heldOn(form, "msCampaignOptions", () => ({
        dateStart: ko.observable(null),
        dateEnd: ko.observable(null),
        operators: ko.observable([]),
        place: ko.observable(null),
        embargo: ko.observable(false),
    }));
    Object.assign(self, held);

    self.placeSelectId = `campaign-place-select-${instances}`;
    self.operatorsSelectId = `campaign-operators-select-${instances}`;
    self.dateStartId = `campaign-date-start-${instances}`;
    self.dateEndId = `campaign-date-end-${instances}`;
    self.optionsLocked = ko.observable(false);
    self.fieldsReady = ko.observable(false);
    self.imageText = ko.observable(null);
    self.initialFields = { place: null, operators: [] };
    self.placePicker = null;
    self.operatorsPicker = null;
    // A date input holds "" while its text is not a day, so the browser's own verdict is kept apart.
    const badStart = ko.observable(false);
    const badEnd = ko.observable(false);
    self.noteStart = (data, event) => {
        badStart(Boolean(event.target.validity?.badInput));
        return true;
    };
    self.noteEnd = (data, event) => {
        badEnd(Boolean(event.target.validity?.badInput));
        return true;
    };
    self.dateProblem = ko.pureComputed(() =>
        datesProblem({
            start: self.dateStart(),
            end: self.dateEnd(),
            badStart: badStart(),
            badEnd: badEnd(),
        }),
    );
    self.embargoConfig = {
        label: t("acEmbargo", "Create under embargo"),
        subtitle: t(
            "acEmbargoSentence",
            "The analyses and samples created are restricted by the site's embargo: its duration, notices and lifting apply, with no date to enter. Components are not restricted. Images from imaging acquisitions are not access-controlled: under embargo, anyone who knows their address can still view them.",
        ),
    };

    const pickers = ko.observable(null);
    self.activeNewResourceInstance = ko.pureComputed(() => {
        const built = pickers();
        return (
            (built &&
                (built.place.newResourceInstance?.() ||
                    built.operators.newResourceInstance?.())) ||
            null
        );
    });
    self.graphNameOf = (graphid) =>
        pickers()?.operators.graphLookup?.[graphid]?.name || "";

    let applying = false;
    let disposed = false;
    const subscriptions = [];

    const applyForm = (state) => {
        applying = true;
        held.dateStart(state.dateStart);
        held.dateEnd(state.dateEnd);
        held.operators(state.operators);
        held.place(state.place);
        held.embargo(state.embargo);
        applying = false;
    };

    const watchOptions = () => {
        for (const option of Object.values(held)) {
            subscriptions.push(
                option.subscribe(() => {
                    if (!applying) form?.dirty?.(true);
                }),
            );
        }
    };

    const optionsNow = () =>
        optionsOf({
            dateStart: self.dateStart(),
            dateEnd: self.dateEnd(),
            operators: self.operators(),
            place: self.place(),
            embargo: self.embargo(),
        });

    const host = createDocumentHost(self, {
        params,
        makeApi: () =>
            createCampaignApi({
                transactionReverseUrl: arches.urls.transaction_reverse,
            }),
        pickerOptions: (store) => ({
            holding: "any",
            withStatus: false,
            fields: () => readFields(store),
        }),
        save: ({ api, workflowId, draft }) => {
            const problem = self.dateProblem();
            return problem
                ? { error: problem }
                : saveDocument({
                      api,
                      workflowId,
                      draft,
                      options: optionsNow(),
                  });
        },
        lockOf: (runOrError) => ({
            locked: lockOf(runOrError).document,
            gone: gone(runOrError),
        }),
        onRun: (run) => {
            applyForm(formOf(run.options));
            self.optionsLocked(!editable(run));
        },
        onLoaded: () => load(),
        resume: async (store) => {
            const run = await store.run();
            return run && run.document_id && !gone(run)
                ? {
                      run_id: run.id,
                      document_id: run.document_id,
                      document_name: "",
                      project_id: run.project_id || null,
                  }
                : null;
        },
        goneText: () =>
            t(
                "acDocumentGone",
                "This campaign no longer exists on the server. Use « Delete » (top right) to close this workflow, then start a new one.",
            ),
    });
    self.inCampaign = true;

    self.imageApi = host.store.api;
    self.imageMb = ko.observable(imageMegabytes());
    self.lacksImage = ko.pureComputed(() => self.imageText() === imageNone());
    self.photosPending = () => form?.dirty?.(true);
    self.savedRunId = ko.pureComputed(() => {
        const kept = form?.savedData?.();
        return kept && kept.run_id && kept.document_id === self.documentId()
            ? kept.run_id
            : null;
    });
    self.imageAttached = () => {
        host.store.drop(host.store.keys.manifest(self.documentId()));
        return loadImage();
    };

    const buildFields = async () => {
        let fields = {};
        try {
            fields = (await readFields(host.store)) || {};
        } catch {
            fields = {};
        }
        await loadReference(host.store, host.store.api);
        self.imageMb(imageMegabytes());
        const idsOf = (field) => fields[field]?.graphids || [];
        const unusable = (ids) =>
            ko.pureComputed(() => self.optionsLocked() || ids.length === 0);
        const operatorIds = [...self.operators()];
        const placeId = self.place();
        const [place, ...operators] = await Promise.all(
            [placeId, ...operatorIds].map((id) =>
                id ? host.picker.projectNameOf(id) : null,
            ),
        );
        if (disposed) return;
        self.initialFields = {
            place: placeId ? { id: placeId, name: place } : null,
            operators: operatorIds.map((id, i) => ({ id, name: operators[i] })),
        };
        self.placePicker = resourcePicker({
            graphids: idsOf("place"),
            multiple: false,
            value: self.place,
            locked: unusable(idsOf("place")),
            placeholder: t("acPlacePlaceholder", "Choose the place"),
        });
        self.operatorsPicker = resourcePicker({
            graphids: idsOf("operators"),
            multiple: true,
            value: self.operators,
            locked: unusable(idsOf("operators")),
            placeholder: t("acOperatorsPlaceholder", "Choose the operators"),
        });
        pickers({ place: self.placePicker, operators: self.operatorsPicker });
        self.fieldsReady(true);
    };

    const next = createLatest();
    const loadImage = async () => {
        const isLatest = next();
        const documentId = self.documentId();
        if (!documentId) {
            self.imageText(null);
            return;
        }
        const text = await loadImageText({
            store: host.store,
            documentId,
            runId: self.savedRunId(),
            api: host.store.api,
        });
        if (isLatest() && !disposed) self.imageText(text);
    };

    const load = async () => {
        await buildFields();
        if (disposed) return;
        watchOptions();
        subscriptions.push(self.documentId.subscribe(loadImage));
        subscriptions.push(self.savedRunId.subscribe(loadImage));
        await loadImage();
    };

    const disposeHost = self.dispose;
    self.dispose = () => {
        disposeHost();
        disposed = true;
        subscriptions.forEach((subscription) => subscription.dispose());
        self.dateProblem.dispose();
        self.savedRunId.dispose();
        self.activeNewResourceInstance.dispose();
        self.lacksImage.dispose();
    };
};

ko.components.register("ac-document-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
