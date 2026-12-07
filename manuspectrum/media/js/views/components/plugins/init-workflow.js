// Arches for Science
// GPL-3.0 license
// https://github.com/archesproject/arches-for-science

import ko from 'knockout';
import arches from 'arches';
import JsonErrorAlertViewModel from 'viewmodels/alert-json';
import initWorkflowTemplate from 'templates/views/components/plugins/init-workflow.htm';
import { groupWorkflows } from 'utils/workflow-groups';

const InitWorkflow = function(params) {
    this.workflows = ko.observableArray([]);
    this.measurementWorkflows = ko.observableArray([]);
    this.helpTemplateData = ko.observableArray([]);

    // Collapsible groups - open by default
    this.showProjectsGroup = ko.observable(true);
    this.showMeasurementGroup = ko.observable(true);

    fetch(arches.urls.api_plugins).then((resp) => {
        if (resp.ok) {
            return resp.json();
        } else {
            params.alert(new JsonErrorAlertViewModel('ep-alert-red', resp.responseJSON));
        }
    }).then((respJSON) => {
        // The API localises `name` (I18n_String) itself, but `config` is raw
        // JSON: our workflow registrations store description as {en, fr}.
        // Resolve it here so the card binding stays a plain string.
        // arches.activeLanguage, NOT document.documentElement.lang: Arches
        // core's base-root.htm hardcodes <html lang="en"> whatever the active
        // language (the same source core viewmodels use, e.g. card.js).
        const lang = (arches.activeLanguage || 'en').split('-')[0];
        const localize = (v) =>
            v && typeof v === 'object' ? (v[lang] || v.en || Object.values(v)[0] || '') : v;
        const workflows = respJSON.reduce((acc, plugin) => {
            if (plugin.config.is_workflow) {
                plugin.url = arches.urls.plugin(plugin.slug);
                plugin.config.description = localize(plugin.config.description);
                acc.push(plugin);
            }
            return acc;
        }, []);

        const groups = groupWorkflows(workflows);
        this.workflows(groups.projects);
        this.measurementWorkflows(groups.measurement);
        this.helpTemplateData(workflows.reduce((acc, workflow) => {
            if (workflow.helptemplate) {
                acc.push({ text: workflow.name, id: workflow.helptemplate });
            }
            return acc;
        }, []));
    });

    this.shouldShowWorkflowHelp = ko.observable(false);
    this.helpTemplateUrl = ko.observable();
    this.isHelpTemplateLoading = ko.observable();
    this.selectedHelpTemplate = ko.observable();
    this.selectedHelpTemplate.subscribe((helpTemplateName) => {
        if (helpTemplateName) {
            this.isHelpTemplateLoading(true);
            this.helpTemplateUrl(arches.urls.help_template + `?template=${helpTemplateName}`);
        } else {
            this.helpTemplateUrl(null);
        }
    });

    this.shouldShowIncompleteWorkflowsModal = ko.observable(false);
    this.requestingUserIsSuperuser = ko.observable(false);

    this.incompleteWorkflows = ko.observableArray([]);
    this.incompleteWorkflows.subscribe((incompleteWorkflows) => {
        if (incompleteWorkflows.length) {
            this.shouldShowIncompleteWorkflowsModal(true);
        }
    });

    fetch(arches.urls.api_user_incomplete_workflows).then((resp) => {
        if (resp.ok) {
            return resp.json();
        } else {
            params.alert(new JsonErrorAlertViewModel('ep-alert-red', resp.responseJSON));
        }
    }).then((respJSON) => {
        this.incompleteWorkflows(respJSON.incomplete_workflows.map((workflowData) => {
            const datetime = new Date(workflowData.created);
            workflowData.created = datetime.toLocaleString();
            return workflowData;
        }));

        this.requestingUserIsSuperuser(respJSON.requesting_user_is_superuser);
    });
};

ko.components.register('init-workflow', {
    viewModel: InitWorkflow,
    template: initWorkflowTemplate
});

export default InitWorkflow;
