import ko from 'knockout';
import mfStepTemplate from 'templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm';

const viewModel = function(params) {
    this.complete = params.form?.complete || ko.observable(false);
};

ko.components.register('mf-document-step', {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
