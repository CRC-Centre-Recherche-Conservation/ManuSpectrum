import {
    busyText,
    deleteWarning,
    errorText,
    goneText,
    noBatchText,
    undoFailedText,
    undoingProgressText,
    undoingText,
    undoReportLines,
    undoSlowText,
} from "./messages";
import { phase, undoProgress } from "./run-state";

const NETWORK_RETRIES = 3;
const UNDO_WAIT_MS = 300000;

const reasonOf = (error) => (error && error.reason) || "bad_response";

/**
 * The sentences of the sequence: `gone` and `noBatch` (the confirmation of a
 * delete with no run behind it), `busy(phase)`, `undoing`,
 * `undoingProgress(progress)`, `undoSlow`, `undoFailed` and `error(error)`.
 */
export const defaultTexts = {
    gone: goneText,
    noBatch: noBatchText,
    busy: busyText,
    undoing: undoingText,
    undoingProgress: undoingProgressText,
    undoSlow: undoSlowText,
    undoFailed: undoFailedText,
    error: errorText,
};

/**
 * How the sequence reads a workflow's runs and reports; the default is the
 * measurement API's: the run answers its own `report`, kept additions are the
 * `kept_modified` list.
 *
 * - `run(api, runId)`: the run, with its top-level `state`.
 * - `report(api, runId, answer)`: the report held by a run answer (`undo` or
 *   `run`), or null; may fetch it. Asked on every answer read while undoing.
 * - `warning(run)`: the text of the confirmation.
 * - `lines(report)`: the lines to show when something was kept (none: nothing).
 * - `failed(report)`: true when the undo left failures.
 * - `progress(run)`: `{done, total, percent}` of the undo from a polled run
 *   (`undoProgress`), or null; shown at each poll.
 * - `texts`: optional, the sentences of the sequence a workflow words itself
 *   (`defaultTexts` names them); each one missing falls back to the
 *   measurement files' wording.
 */
export const defaultRead = {
    run: (api, runId) => api.run(runId),
    report: (api, runId, answer) => answer.report,
    warning: deleteWarning,
    lines: (report) =>
        report && report.kept_modified && report.kept_modified.length > 0
            ? undoReportLines(report)
            : [],
    failed: (report) => Boolean(report && report.failed > 0),
    progress: (run) => undoProgress(run && run.counts),
};

let running = null;

/**
 * The « Supprimer » sequence: undo what the batch added, then delete the
 * workflow history. Resolves to `{leave, message?}`: `leave` is true once the
 * history is gone; otherwise `message` tells why the page stays.
 *
 * 1. The run is read. A vanished run (`gone`: bodyless 404) asks for the
 *    confirmation of `goneText()` (`noBatchText()` when `created()` says the
 *    workflow never saved its first step, so no batch ever existed), then
 *    only the history is deleted. A
 *    refused read (`forbidden`: the session ended) or any other failure
 *    stops with its text and deletes nothing.
 * 2. A run `writing` or `preparing` is refused without a question.
 * 3. `confirm(read.warning(run))`; false stops.
 * 4. `api.undo`. `undoing` is polled every `pollMs` (`sleep` first, then
 *    read) until `undone`, or until `undoing` with `report.failed > 0`: the
 *    history is kept, and another call asks again and retries the failures.
 *    `onWait` gets `undoingText()` first, then the progress line of
 *    `read.progress(run)` at each poll that has one.
 *    A run that vanishes meanwhile counts as undone. The wait is bounded by
 *    `maxWaitMs`: past it the history is kept with `undoSlowText()`.
 * 5. A report with items kept is shown through `onReport(lines)`.
 * 6. `api.forgetWorkflow(runId)`.
 *
 * `read` (see `defaultRead`) adapts the reads to another API. A call while one
 * runs returns the running call's promise.
 */
export const deleteBatch = (options) => {
    if (running) return running;
    running = sequence(options).finally(() => {
        running = null;
    });
    return running;
};

const forget = async (api, runId, text) => {
    try {
        await api.forgetWorkflow(runId);
        return { leave: true };
    } catch (error) {
        return { leave: false, message: text.error(error) };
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
    maxWaitMs = UNDO_WAIT_MS,
    created = () => true,
    read = defaultRead,
}) => {
    const text = { ...defaultTexts, ...read.texts };
    let run;
    try {
        run = await read.run(api, runId);
    } catch (error) {
        if (reasonOf(error) !== "gone") {
            return { leave: false, message: text.error(error) };
        }
        const question = created() ? text.gone() : text.noBatch();
        if (!(await confirm(question))) return { leave: false };
        return forget(api, runId, text);
    }

    const current = phase(run);
    if (current === "writing" || current === "preparing") {
        return { leave: false, message: text.busy(current) };
    }
    if (!(await confirm(read.warning(run)))) return { leave: false };

    let answer;
    try {
        answer = await api.undo(runId);
    } catch (error) {
        if (reasonOf(error) === "gone") return forget(api, runId, text);
        return { leave: false, message: text.error(error) };
    }

    let report;
    try {
        report = await read.report(api, runId, answer);
    } catch (error) {
        if (reasonOf(error) === "gone") return forget(api, runId, text);
        return { leave: false, message: text.error(error) };
    }
    if (phase(answer) === "undoing") {
        onWait(text.undoing());
        let failures = 0;
        let waited = 0;
        for (;;) {
            if (waited >= maxWaitMs) {
                return { leave: false, message: text.undoSlow() };
            }
            await sleep(pollMs);
            waited += pollMs;
            let polled;
            try {
                polled = await read.run(api, runId);
                report = (await read.report(api, runId, polled)) || report;
            } catch (error) {
                const reason = reasonOf(error);
                if (reason === "gone") break;
                failures += 1;
                if (reason !== "network" || failures >= NETWORK_RETRIES) {
                    return { leave: false, message: text.error(error) };
                }
                continue;
            }
            failures = 0;
            if (phase(polled) === "undone") break;
            const progress = read.progress && read.progress(polled);
            if (progress) onWait(text.undoingProgress(progress));
            if (phase(polled) === "undoing" && read.failed(report)) {
                return { leave: false, message: text.undoFailed() };
            }
        }
    }

    const lines = read.lines(report);
    if (lines.length > 0) await onReport(lines);
    return forget(api, runId, text);
};
