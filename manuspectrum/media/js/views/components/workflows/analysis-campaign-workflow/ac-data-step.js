/**
 * Analysis campaign workflow, step "Your data": the shell the step's task fills.
 * Takes the workflow's params and keeps nothing to dispose.
 */
import ko from "knockout";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-data-step.htm";

const viewModel = function (params) {
    this.params = params;
    this.dispose = () => {};
};

ko.components.register("ac-data-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
