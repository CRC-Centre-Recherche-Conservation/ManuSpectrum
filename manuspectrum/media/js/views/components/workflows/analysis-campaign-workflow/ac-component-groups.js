/**
 * Analysis campaign workflow: which Component each group of rows targets.
 *
 * One line per group (page × lab word): the groups to decide first, each with
 * a select of the Document's Components (the proposed ones first), « + Create »
 * (names, type and colour on a form under the line) and « Whole document ».
 * A decided group the server still lets change (`changeable`) has the same
 * select on its current choice; one with a written row shows its choice as
 * text. Params: `lines` (observable, `groupRows` of
 * `utils/analysis-campaign/components`), `targets` (observable, `GET targets`),
 * `editable`, `busy` (observables), `onDecide(line, choice)` (a promise of
 * whether the decision was taken), `onFiche(line)` (opens the full card).
 */
import ko from "knockout";
import {
    choiceFrom,
    createError,
    defaultName,
    selectOptions,
    selectValue,
    textIn,
} from "utils/analysis-campaign/components";
import { t, tv } from "utils/i18n";
import {
    languageCodes,
    languageLabel,
    shownLanguage,
} from "utils/measurement-files/reference";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-component-groups.htm";

let groupsShown = 0;

const viewModel = function (params) {
    const self = this;
    const lines = params.lines;
    const targets = params.targets;

    self.lines = lines;
    self.editable = params.editable;
    self.busy = params.busy;
    self.drafting = ko.observable(null);

    // Open while a group waits for a choice, until the person folds or opens it.
    groupsShown += 1;
    self.bodyId = `component-groups-${groupsShown}`;
    const pending = ko.pureComputed(
        () => lines().filter((line) => !line.decided).length,
    );
    const chosen = ko.observable(null);
    const settleOpen = () => {
        if (chosen() === null && lines().length) chosen(pending() > 0);
    };
    settleOpen();
    const watch = lines.subscribe(settleOpen);
    self.open = ko.pureComputed(() => chosen() === true);
    self.toggle = () => chosen(!self.open());
    self.title = ko.pureComputed(() =>
        pending() > 0
            ? tv("acGroupsToChoose", "Components to choose ({n})", {
                  n: pending(),
              })
            : t("acGroupsChosen", "Components (all chosen)"),
    );

    self.optionsOf = (line) => selectOptions(line, targets());
    self.valueOf = (line) => selectValue(line);
    self.selectLabel = (line) =>
        `${t("acColumnComponent", "Component")}: ${line.word}`;
    self.folioText = (line) => line.folio || "—";
    self.codesText = (line) => line.codes.join(", ");

    const typeOptions = ko.pureComputed(() => [
        { value: "", label: t("acTypePlaceholder", "Choose a type…") },
        ...(targets().component_types || []).map((type) => ({
            value: type.id,
            label: textIn(type),
        })),
    ]);
    const colourOptions = ko.pureComputed(() => [
        { value: "", label: "" },
        ...(targets().colours || []).map((colour) => ({
            value: colour.id,
            label: textIn(colour),
        })),
    ]);
    self.typeOptions = typeOptions;
    self.colourOptions = colourOptions;

    const settle = async (line, select, choice) => {
        const taken = await params.onDecide(line, choice);
        if (!taken) select.value = selectValue(line);
    };

    self.chosen = (line, event) => {
        const select = event.target;
        const choice = choiceFrom(select.value);
        if (!choice) return;
        if (choice.action === "create") {
            self.drafting({
                key: line.key,
                names: languageCodes().map((code) => ({
                    code,
                    label: tv("acDraftNameIn", "Name ({language})", {
                        language: languageLabel(code),
                    }),
                    value: ko.observable(
                        code === shownLanguage() ? defaultName(line) : "",
                    ),
                })),
                type: ko.observable(""),
                colour: ko.observable(""),
                error: ko.observable(null),
            });
            return;
        }
        settle(line, select, choice);
    };

    self.isDrafting = (line) =>
        Boolean(self.drafting()) && self.drafting().key === line.key;

    self.cancelDraft = () => self.drafting(null);

    self.createGroup = async (line) => {
        const draft = self.drafting();
        if (!draft) return;
        const choice = {
            action: "create",
            name: Object.fromEntries(
                draft.names.map((name) => [name.code, name.value()]),
            ),
            type: draft.type(),
            colour: draft.colour(),
        };
        const error = createError(choice);
        draft.error(error);
        if (error) return;
        if (await params.onDecide(line, choice)) self.drafting(null);
    };

    self.fiche = (line, event) => params.onFiche(line, event);

    self.dispose = () => {
        watch.dispose();
        pending.dispose();
        self.open.dispose();
        self.title.dispose();
        typeOptions.dispose();
        colourOptions.dispose();
    };
};

ko.components.register("ac-component-groups", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
