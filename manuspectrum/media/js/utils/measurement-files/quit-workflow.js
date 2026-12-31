import { deleteBatch } from "./delete-batch";

/**
 * The « Delete » of a lab workflow page: runs `deleteBatch` for *runId* and
 * reacts to its outcome.
 *
 * - `alertOf(type, text, cancel)` shows the page's alert (`createAlertOf`);
 * - `loading(text | false)` shows or clears the page's loading mask;
 * - `showReport(alertOf, lines)` shows the undo report when something was kept;
 * - `created()` says whether the workflow ever saved its first step;
 * - `read` adapts the sequence to the workflow's API (see `defaultRead`);
 * - `leave()` goes to the workflows page once the history is gone.
 *
 * When the history stays, the loading mask is cleared and the reason, if
 * there is one, is shown.
 */
export const quitSequence = async ({
    api,
    runId,
    created,
    alertOf,
    loading,
    showReport,
    read,
    leave,
}) => {
    const outcome = await deleteBatch({
        api,
        runId,
        created,
        read,
        confirm: (text) => alertOf("ep-alert-red", text, true),
        onWait: (text) => loading(text),
        onReport: (lines) => {
            loading(false);
            return showReport(alertOf, lines);
        },
    });
    if (outcome.leave) {
        leave();
        return;
    }
    loading(false);
    if (outcome.message) await alertOf("ep-alert-red", outcome.message, false);
};
