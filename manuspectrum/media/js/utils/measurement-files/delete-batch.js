import {
    deleteWarning,
    errorText,
    goneText,
    undoFailedText,
    undoingText,
    undoReportLines,
} from "./messages";
import { phase } from "./run-state";

const NETWORK_RETRIES = 3;

const reasonOf = (error) => (error && error.reason) || "bad_response";

let running = null;

/**
 * The « Supprimer » sequence: undo what the batch added, then delete the
 * workflow history. Resolves to `{leave, message?}`: `leave` is true once the
 * history is gone; otherwise `message` tells why the page stays.
 *
 * 1. The run is read. A vanished run (`gone`: bodyless 404) asks for the
 *    confirmation of `goneText()`, then only the history is deleted. A
 *    refused read (`forbidden`: the session ended) or any other failure
 *    stops with its text and deletes nothing.
 * 2. A run `writing` or `preparing` is refused without a question.
 * 3. `confirm(deleteWarning(run))`; false stops.
 * 4. `api.undo`. `undoing` is polled every `pollMs` (`sleep` first, then
 *    read) until `undone`, or until `undoing` with `report.failed > 0`: the
 *    history is kept, and another call asks again and retries the failures.
 *    A run that vanishes meanwhile counts as undone.
 * 5. A report with items kept is shown through `onReport(lines)`.
 * 6. `api.forgetWorkflow(runId)`.
 *
 * A call while one runs returns the running call's promise.
 */
export const deleteBatch = (options) => {
    if (running) return running;
    running = sequence(options).finally(() => {
        running = null;
    });
    return running;
};

const forget = async (api, runId) => {
    try {
        await api.forgetWorkflow(runId);
        return { leave: true };
    } catch (error) {
        return { leave: false, message: errorText(error) };
    }
};

const sequence = async ({
    api,
    runId,
    confirm,
    onWait = () => {},
    onReport = async () => {},
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
    pollMs = 2000,
}) => {
    let run;
    try {
        run = await api.run(runId);
    } catch (error) {
        if (reasonOf(error) !== "gone") {
            return { leave: false, message: errorText(error) };
        }
        if (!(await confirm(goneText()))) return { leave: false };
        return forget(api, runId);
    }

    const current = phase(run);
    if (current === "writing" || current === "preparing") {
        return { leave: false, message: errorText(current) };
    }
    if (!(await confirm(deleteWarning(run)))) return { leave: false };

    let answer;
    try {
        answer = await api.undo(runId);
    } catch (error) {
        if (reasonOf(error) === "gone") return forget(api, runId);
        return { leave: false, message: errorText(error) };
    }

    let report = answer.report;
    if (phase(answer) === "undoing") {
        onWait(undoingText());
        let failures = 0;
        for (;;) {
            await sleep(pollMs);
            let polled;
            try {
                polled = await api.run(runId);
            } catch (error) {
                const reason = reasonOf(error);
                if (reason === "gone") break;
                failures += 1;
                if (reason !== "network" || failures >= NETWORK_RETRIES) {
                    return { leave: false, message: errorText(error) };
                }
                continue;
            }
            failures = 0;
            report = polled.report || report;
            if (phase(polled) === "undone") break;
            if (phase(polled) === "undoing" && report && report.failed > 0) {
                return { leave: false, message: undoFailedText() };
            }
        }
    }

    if (report && report.kept_modified && report.kept_modified.length > 0) {
        await onReport(undoReportLines(report));
    }
    return forget(api, runId);
};
