import { alertHtml } from "utils/alert-text";
import { t } from "utils/i18n";

/**
 * The `alertOf(type, text, cancel)` of a plugin: shows an `AlertViewModel`
 * through `show(alert)` and resolves when it is dismissed.
 *
 * - `OK` resolves true, `Cancel` false;
 * - the × of the alert (`close`, which Arches binds to neither button)
 *   settles the promise as well: false for a question (`cancel` true), true
 *   for a notice, so a sequence waiting on it never stays pending.
 */
export const createAlertOf =
    ({ AlertViewModel, show, title }) =>
    (type, text, cancel) =>
        new Promise((resolve) => {
            const alert = new AlertViewModel(
                type,
                title,
                alertHtml(text),
                cancel ? () => resolve(false) : undefined,
                () => resolve(true),
            );
            const close = alert.close;
            alert.close = () => {
                close();
                // `ok` and `cancel` call `close` first and settle right after.
                Promise.resolve().then(() => resolve(!cancel));
            };
            show(alert);
        });

/**
 * The undo report as a blue alert, one line per `\n`, scrolling when long
 * (`.mf-alert-report`). Resolves when it is closed.
 */
export const showUndoReport = (alertOf, lines) =>
    alertOf("ep-alert-blue mf-alert-report", lines.join("\n"), false);

/**
 * Shows a save outcome in the page's alert, which a step rebuilt by Arches
 * during the save does not lose. `params` is a step component's params
 * (`pageVm`, `form`); nothing is shown without them (a step rendered alone).
 * `text` is plain text, escaped here.
 */
export const showPageAlert = (params, type, title, text) => {
    const pageVm = params && params.pageVm;
    const form = params && params.form;
    if (!pageVm || !pageVm.alert || !form || !form.AlertViewModel) return;
    pageVm.alert(new form.AlertViewModel(type, title, alertHtml(text)));
};

/** A save that did not complete: red alert titled « The step was not saved ». */
export const saveFailedAlert = (params, text) =>
    showPageAlert(
        params,
        "ep-alert-red",
        t("mfSaveFailedTitle", "The step was not saved"),
        text,
    );

/** A save that kept the step incomplete: blue alert titled « Step saved ». */
export const savedAlert = (params, text) =>
    showPageAlert(
        params,
        "ep-alert-blue",
        t("mfSavedTitle", "Step saved"),
        text,
    );

/**
 * A question in the page's alert (`params` as for `showPageAlert`): resolves
 * true on OK, false on the other button or the ×. A page with no alert
 * resolves true: there is nobody to ask. `text` is plain text, escaped here.
 */
export const askInPage = (params, title, text) => {
    const pageVm = params && params.pageVm;
    const form = params && params.form;
    if (!pageVm || !pageVm.alert || !form || !form.AlertViewModel) {
        return Promise.resolve(true);
    }
    return createAlertOf({
        AlertViewModel: form.AlertViewModel,
        show: (alert) => pageVm.alert(alert),
        title,
    })("ep-alert-blue", text, true);
};
