/**
 * The error state the Run and Review steps share: an action's error shows
 * until the next action, a failed poll until the next poll succeeds.
 */
import ko from "knockout";
import { errorText } from "utils/measurement-files/messages";

const FOCUS_ROOTS = ".mf-review-frame, .mf-col, dialog";

/** A button that goes drops the focus: back to the first control of its step. */
const keepFocus = (root) => {
    if (document.activeElement !== document.body) return;
    root?.querySelector("input, select, button:not(.close)")?.focus();
};

/**
 * `{ action, poll, error, fail, canDismiss, dismiss }`: `action` and `poll`
 * are observables of a text (or null), `error` the one the page shows (the
 * action's first). `fail(error, { onGone })` shows a failed action: a run
 * that is `gone` calls `onGone()` first, then shows its text like any other.
 * A failed action's error can be closed (`canDismiss`, `dismiss(data, event)`
 * bound on its button); the error of a run that is gone, which nothing
 * outlives, and a poll's, which goes by itself, stay.
 */
export const createStepErrors = () => {
    const action = ko.observable(null);
    const poll = ko.observable(null);
    const error = ko.pureComputed(() => action() || poll());
    const fail = (failure, { onGone } = {}) => {
        const gone = Boolean(failure) && failure.reason === "gone";
        if (gone && onGone) onGone();
        action(errorText(gone ? "gone" : failure));
    };
    const canDismiss = ko.pureComputed(
        () => Boolean(action()) && action() !== errorText("gone"),
    );
    const dismiss = (data, event) => {
        const root = event && event.target.closest(FOCUS_ROOTS);
        action(null);
        keepFocus(root);
    };
    return { action, poll, error, fail, canDismiss, dismiss };
};
