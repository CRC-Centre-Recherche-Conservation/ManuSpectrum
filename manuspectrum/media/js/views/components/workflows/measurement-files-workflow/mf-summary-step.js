import ko from 'knockout';
import mfStepTemplate from 'templates/views/components/workflows/measurement-files-workflow/mf-summary-step.htm';

const viewModel = function(params) {
    this.complete = params.form?.complete || ko.observable(false);
};

ko.components.register('mf-summary-step', {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
