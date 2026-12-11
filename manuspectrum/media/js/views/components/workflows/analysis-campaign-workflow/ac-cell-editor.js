/**
 * Analysis campaign workflow: the control that types a value into a cell or a
 * column. Param: `editor`, an observable of the editor model the table step
 * builds (`kind`: `text`, `folio`, `family`, `date` or `sample`; its
 * observables `input`, `start`, `end`, `startBad`, `endBad` and `error`). The buttons and the key
 * handling belong to the form around it.
 */
import ko from "knockout";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-cell-editor.htm";

const viewModel = function (params) {
    this.editor = params.editor;
    // The caret would otherwise open at the end of the old value, and a typed value would be appended to it.
    // A native date input holds "" while its text is not a complete day: the
    // form refuses it with the message instead of reading it as "no date".
    this.checkDay = (flag, data, event) => {
        flag(Boolean(event.target.validity && event.target.validity.badInput));
        return true;
    };
    this.selectText = (data, event) => {
        if (event.target && event.target.select) event.target.select();
        return true;
    };
};

ko.components.register("ac-cell-editor", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
