/**
 * Analysis campaign workflow: the instrument used for each technique.
 *
 * One Arches `resource-instance-select` per technique family present among
 * the rows, saved as `options.instruments` (`PATCH options {instruments}`),
 * keeping the instruments of families no row holds now. Params: `api`,
 * `runId`, `store` (the fields are read once), `families` and `options`
 * (observables: the families present, the run's options), `locked`
 * (observable), `opener` (a function giving the element that opened the
 * dialog), `onSaved(run)`, `onClose`.
 */
import ko from "knockout";
import $ from "jquery";
import "bindings/select2-query";
import ResourceInstanceSelectViewModel from "viewmodels/resource-instance-select";
import resourceUtils from "utils/resource";
import {
    droppedText,
    instrumentsBody,
    instrumentsOf,
} from "utils/analysis-campaign/instruments";
import { t } from "utils/i18n";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { loadReference } from "utils/measurement-files/reference";
import { familyLabel } from "utils/measurement-files/review-step";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-instruments-dialog.htm";

let instances = 0;

const nameOf = async (id) => {
    try {
        const hit = await resourceUtils.lookupResourceInstanceData(id, {});
        return hit?._source?.displayname || id;
    } catch {
        return id;
    }
};

const viewModel = function (params) {
    const self = this;
    instances += 1;
    const saved = instrumentsOf(ko.unwrap(params.options));
    const families = [...ko.unwrap(params.families)];

    self.titleId = `campaign-instruments-title-${instances}`;
    self.dialogId = `campaign-instruments-${instances}`;
    self.opener = params.opener();
    self.ready = ko.observable(false);
    self.busy = ko.observable(false);
    self.error = ko.observable(null);
    self.notice = ko.observable(null);
    self.locked = ko.pureComputed(
        () => self.busy() || Boolean(ko.unwrap(params.locked)),
    );
    self.entries = [];
    self.empty = families.length === 0;
    self.close = () => params.onClose();

    self.configOf = (entry) => ({
        ...entry.picker.select2Config,
        dropdownParent: $(`#${self.dialogId}`),
    });

    const load = async () => {
        let fields = {};
        try {
            await loadReference(params.store, params.api);
            fields =
                (await params.store.memo(params.store.keys.fields, () =>
                    params.api.fields(),
                )) || {};
        } catch (error) {
            self.error(campaignErrorText(error));
        }
        const graphids =
            (fields.instrument && fields.instrument.graphids) || [];
        const names = await Promise.all(
            families.map((family) =>
                saved[family] ? nameOf(saved[family]) : null,
            ),
        );
        self.entries = families.map((family, index) => {
            const picker = {};
            const value = ko.observable(saved[family] || null);
            ResourceInstanceSelectViewModel.apply(picker, [
                {
                    graphids,
                    value,
                    config: ko.observable({
                        placeholder: t(
                            "acInstrumentPlaceholder",
                            "Choose an instrument",
                        ),
                    }),
                    allowInstanceCreation: false,
                    displayOntologyTable: false,
                    renderContext: "workflow",
                    multiple: false,
                    onlyManageResourceIds: true,
                    form: {
                        locked: ko.pureComputed(
                            () => self.locked() || graphids.length === 0,
                        ),
                    },
                },
            ]);
            return {
                family,
                label: familyLabel(family),
                selectId: `campaign-instrument-${instances}-${family}`,
                picker,
                value,
                initial: saved[family]
                    ? { id: saved[family], name: names[index] }
                    : null,
            };
        });
        self.ready(true);
    };

    self.save = async () => {
        if (self.locked()) return;
        self.busy(true);
        self.error(null);
        self.notice(null);
        try {
            const chosen = Object.fromEntries(
                self.entries.map((entry) => [entry.family, entry.value()]),
            );
            const body = instrumentsBody(families, chosen, saved);
            const run = await params.api.setOptions(params.runId, body);
            params.onSaved(run);
            const dropped = droppedText(
                body.instruments,
                run.options && run.options.instruments,
            );
            if (dropped) self.notice(dropped);
            else self.close();
        } catch (error) {
            self.error(campaignErrorText(error));
        } finally {
            self.busy(false);
        }
    };

    self.intro = t(
        "acInstrumentsIntro",
        "Choose the instrument used for each technique of the table.",
    );

    self.dispose = () => self.locked.dispose();

    load();
};

ko.components.register("ac-instruments-dialog", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
