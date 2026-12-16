/**
 * Analysis campaign workflow: the files panel of step 2 (`Data`).
 *
 * A side `<dialog>` that lists the deposited files as the server pages them
 * (all, in no row, set aside) with what each file is, the actions it allows
 * (`utils/analysis-campaign/files`), its display and its preview. The display
 * menu, the create panel and the preview are the measurement workflow's
 * (`display-controls`, `mf-display-menu`, `mf-display-create`,
 * `mf-file-preview`). An image shows a lazy thumbnail from the run's preview
 * route (never the original); an isolated one says whether it is a view of a
 * measurement or an analysis of its own and offers the switch.
 *
 * Params: `store` (its `api` is the client the panel reads and writes
 * through), `runId`, `run()` (the flat run, read for what may
 * change), `filter` (the list it opens on), `row` (`{id, label}`: the files of
 * that one row, in one page, with no filter and no pager), `opener` (the
 * element focus returns to), `onClose`, `onChanged()` (after a decision, so
 * the step re-reads what it counts), `onGone()` (the row is gone: the opener
 * recalculates; without it the refusal is shown).
 */
import ko from "knockout";
import { t, tv } from "utils/i18n";
import {
    FILTERS,
    actionLabel,
    decisionOf,
    fileActions,
    fileView,
    filterLabel,
    pageQuery,
} from "utils/analysis-campaign/files";
import { thumbnailOf } from "utils/analysis-campaign/images";
import { canPreview, displayCell } from "utils/measurement-files/display-step";
import { actionToast, plural } from "utils/measurement-files/messages";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { createToaster } from "utils/measurement-files/toast";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import { createDisplayControls } from "views/components/workflows/measurement-files-workflow/display-controls";
import "views/components/workflows/measurement-files-workflow/mf-display-create";
import "views/components/workflows/measurement-files-workflow/mf-display-menu";
import "views/components/workflows/measurement-files-workflow/mf-file-preview";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-files-panel.htm";

const TOAST_MS = 7000;
let panels = 0;

const viewModel = function (params) {
    const self = this;
    const { store, runId } = params;
    const api = store.api;
    const row = params.row && params.row.id ? params.row : null;
    let disposed = false;
    let latest = 0;
    panels += 1;

    self.titleId = `campaign-files-title-${panels}`;
    self.filter = ko.observable(
        FILTERS.includes(params.filter) ? params.filter : "all",
    );
    self.page = ko.observable(1);
    self.pages = ko.observable(1);
    self.total = ko.observable(0);
    self.files = ko.observableArray([]);
    self.loading = ko.observable(true);
    self.busy = ko.observable(false);
    // A failed decision's error stays until it is closed; the list's, until a read succeeds.
    const errors = createStepErrors();
    self.error = errors.error;
    self.canDismiss = errors.canDismiss;
    self.dismissError = errors.dismiss;
    self.toast = ko.observable(null);
    self.filters = FILTERS.map((key) => ({ key, label: filterLabel(key) }));
    self.byRow = Boolean(row);

    const run = () => params.run();
    const editable = () => run() && run().state === "review";

    self.totalText = ko.pureComputed(() =>
        plural(self.total(), "mfFileCount", "{n} file", "{n} files"),
    );
    self.pageText = ko.pureComputed(() =>
        tv("acPage", "Page {page} of {pages}", {
            page: self.page(),
            pages: self.pages(),
        }),
    );
    self.canPrevious = ko.pureComputed(
        () => self.page() > 1 && !self.loading(),
    );
    self.canNext = ko.pureComputed(
        () => self.page() < self.pages() && !self.loading(),
    );
    self.empty = ko.pureComputed(
        () => !self.loading() && !self.error() && !self.files().length,
    );

    const toaster = createToaster((value) => self.toast(value), TOAST_MS);
    const showToast = toaster.show;

    const load = async () => {
        const mine = (latest += 1);
        self.loading(true);
        try {
            const query = row
                ? { row: row.id }
                : pageQuery(self.filter(), self.page());
            const answer = await store.memo(
                store.keys.files(
                    row ? `row:${row.id}` : self.filter(),
                    query.page || 1,
                ),
                () => api.listFiles(runId, query),
            );
            if (mine !== latest || disposed) return;
            self.files(answer.files || []);
            self.total(answer.total || 0);
            self.pages(answer.pages || 1);
            errors.poll(null);
        } catch (error) {
            if (mine === latest && !disposed) {
                if (row && error && error.reason === "gone" && params.onGone) {
                    params.onGone();
                } else {
                    errors.poll(campaignErrorText(error));
                }
            }
        } finally {
            if (mine === latest && !disposed) self.loading(false);
        }
    };

    const reload = () => {
        display.clearPreviews();
        return load();
    };

    const decide = async (action, ids, config) => {
        if (!editable()) return { ok: false };
        self.busy(true);
        errors.action(null);
        try {
            const answer = await api.decideFiles(runId, action, ids, config);
            showToast(actionToast(action, answer));
            await reload();
            await params.onChanged();
            return { ok: true };
        } catch (error) {
            const text = campaignErrorText(error);
            if (error && error.reason === "nothing_changed") {
                showToast(text);
            } else {
                errors.action(text);
                await reload();
                await params.onChanged();
            }
            return { ok: false, text };
        } finally {
            self.busy(false);
        }
    };

    const display = createDisplayControls({
        perform: (action, ids, actionParams) =>
            decide(
                action === "apply_display" ? "display" : action,
                ids,
                actionParams && actionParams.config_id,
            ),
        targets: (files) =>
            editable()
                ? files
                      .filter((file) =>
                          fileActions(file, run()).includes("display"),
                      )
                      .map((file) => ({ ...file, technique: null }))
                : [],
        allRows: () => self.files(),
        previewOf: (id) => api.preview(runId, id),
        setError: (text) => errors.action(text),
        isDisposed: () => disposed,
        restoreTechnique: false,
    });
    self.menu = display.menu;
    self.createPanel = display.createPanel;
    self.openPreview = display.openPreview;

    self.view = fileView;
    self.actionsOf = (file) => fileActions(file, run());
    self.actionLabel = actionLabel;
    self.anyNoDisplay = ko.pureComputed(() =>
        self
            .files()
            .some(
                (file) =>
                    self.canChoose(file) && self.cell(file).kind === "none",
            ),
    );
    self.cell = (file) => displayCell(file);
    self.canChoose = (file) =>
        display.displayAvailable() &&
        self.cell(file).choosable &&
        fileActions(file, run()).includes("display");
    self.canPreview = (file) => Boolean(file.id) && canPreview(file);
    self.chooseDisplay = (file, event) => display.chooseDisplay([file], event);
    self.togglePreview = display.togglePreview;
    self.closePreview = display.closePreview;
    self.previewParams = (file) =>
        display.previewParams(
            { ...file, cause: (file.cause && file.cause.code) || "" },
            self.canChoose(file),
        );
    self.act = (file, action, event) =>
        action === "display"
            ? display.chooseDisplay([file], event)
            : decide(decisionOf(action), [file.id]);
    self.thumbnail = (file) =>
        thumbnailOf(file, (id, width) => api.imageUrl(runId, id, width));
    self.thumbnailFailed = (data, event) => {
        event.target.hidden = true;
    };
    self.rowLabel = (name) => tv("acFilePreview", "Preview {name}", { name });

    self.setFilter = (key) => {
        if (key === self.filter()) return;
        self.filter(key);
        self.page(1);
        display.openPreview(null);
        load();
    };
    self.previous = () => {
        self.page(self.page() - 1);
        load();
    };
    self.next = () => {
        self.page(self.page() + 1);
        load();
    };
    self.dismissToast = toaster.dismiss;
    self.close = () => params.onClose();
    self.opener = params.opener;
    self.title = row
        ? tv("acFilesOfRow", "Files of {label}", { label: row.label })
        : t("acFilesTitle", "Files");

    self.dispose = () => {
        disposed = true;
        toaster.stop();
    };

    display
        .loadConfigs()
        .catch(() =>
            errors.action(
                t("mfDisplaysFailed", "The displays could not be loaded."),
            ),
        );
    load();
};

ko.components.register("ac-files-panel", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
