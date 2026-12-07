/**
 * The error state the Run and Review steps share: an action's error shows
 * until the next action, a failed poll until the next poll succeeds.
 */
import ko from "knockout";
import { errorText } from "utils/measurement-files/messages";

/**
 * `{ action, poll, error, fail }`: `action` and `poll` are observables of a
 * text (or null), `error` the one the page shows (the action's first).
 * `fail(error, { onGone })` shows a failed action: a run that is `gone` calls
 * `onGone()` first, then shows its text like any other.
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
    return { action, poll, error, fail };
};
