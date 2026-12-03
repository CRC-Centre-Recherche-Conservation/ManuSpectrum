/**
 * Analysis campaign workflow, step "Document": the shell the step's task fills.
 * Takes the workflow's params and keeps nothing to dispose.
 */
import ko from "knockout";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-document-step.htm";

const viewModel = function (params) {
    this.params = params;
    this.dispose = () => {};
};

ko.components.register("ac-document-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
