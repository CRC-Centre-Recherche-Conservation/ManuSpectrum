/**
 * Measurement files workflow, step 1 (Document).
 *
 * Project and Document pickers, the status card of the chosen Document and the
 * creation of the batch's run. Output: the history value
 * `{run_id, document_id, document_name, project_id}`, read by the next steps
 * as `params.documentStep`. Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import arches from "arches";
import { createApi } from "utils/measurement-files/api";
import { createDocumentHost } from "views/components/workflows/measurement-files-workflow/document-host";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm";

const viewModel = function (params) {
    createDocumentHost(this, {
        params,
        makeApi: () =>
            createApi({
                transactionReverseUrl: arches.urls.transaction_reverse,
            }),
    });
};

ko.components.register("mf-document-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
