import { errorText } from "./messages";
import { createRunPoller } from "./poll";
import { phase as phaseOf } from "./run-state";
import { isBusy } from "./run-step";

/**
 * The write controls the Run step of each lab workflow shares: the poller of
 * a writing run and the requests that start, stop or retry it.
 *
 * `store` is the run store of the step. The step keeps its own observables
 * and passes what the controls read or set as functions: `current()` the phase
 * shown, `busy(value?)` the pending-request flag (a Knockout observable
 * serves), `applyRun(run)` the step's reading of an answer, `setError(text,
 * step)` the action error and the step to go back to, `hint(error, phase)` the
 * `{text, step}` of a refused request, `fail(error)` a run that is gone,
 * `pollError(text | null)`, and `accepted(answer, restart)` what the step does
 * once the server took a request (its phase from the answer, the history
 * value, the clock).
 *
 * `send(call, { restart })` calls `call(runId)` unless a request is pending;
 * on an answer it forgets the cached run, hands it to `accepted` and follows
 * a writing run; on a refusal it re-reads the run, shows `hint` and follows
 * the run again if it writes. `poller` is stopped by the step's `dispose`.
 */
export const createWriteDriver = ({
    store,
    current,
    busy,
    applyRun,
    setError,
    hint,
    fail,
    pollError,
    accepted,
}) => {
    const poller = createRunPoller({
        store,
        onUpdate: (run) => {
            pollError(null);
            applyRun(run);
        },
        onGone: fail,
        onError: (error) => pollError(errorText(error)),
        isDone: (run) => !isBusy(phaseOf(run)),
    });

    const failure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return;
        }
        try {
            applyRun(await store.run({ fresh: true }));
        } catch {
            /* the refusal below is shown whatever the re-read says */
        }
        const shown = hint(error, current());
        setError(shown.text, shown.step);
        if (current() === "writing") poller.start();
    };

    const send = async (call, { restart } = {}) => {
        if (busy()) return;
        busy(true);
        setError(null);
        try {
            const answer = await call(store.runId);
            store.forgetRun();
            accepted(answer, restart);
            if (current() === "writing") poller.start();
        } catch (error) {
            await failure(error);
        } finally {
            busy(false);
        }
    };

    return { poller, send };
};
