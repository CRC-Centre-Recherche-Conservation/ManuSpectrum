const FATAL = new Set(["gone", "forbidden"]);

/**
 * The one timer of the measurement workflow: steps never schedule their own.
 *
 * Runs `tick()` in a `setTimeout` chain, so two ticks never overlap. A result
 * goes to `onUpdate`; `isDone(result)` stops the poller. A failed tick goes to
 * `onError(error, {fatal})` and doubles the wait (up to `maxInterval`), a
 * success restores `interval`. `gone` and `forbidden` are fatal and stop it.
 * While `doc.hidden` no tick runs; a `visibilitychange` to visible ticks at once.
 */
export const createPoller = ({
    tick,
    onUpdate,
    onError,
    isDone = () => false,
    interval = 2000,
    maxInterval = 30000,
    doc = document,
}) => {
    let timer = null;
    let running = false;
    let inFlight = false;
    let failures = 0;

    const clear = () => {
        if (timer !== null) {
            clearTimeout(timer);
            timer = null;
        }
    };

    const schedule = (delay) => {
        clear();
        if (running) timer = setTimeout(run, delay);
    };

    const run = async () => {
        timer = null;
        if (!running || inFlight) return;
        if (doc.hidden) return;
        inFlight = true;
        let next = interval;
        try {
            const result = await tick();
            if (!running) return;
            failures = 0;
            onUpdate(result);
            if (isDone(result)) {
                stop();
                return;
            }
        } catch (error) {
            if (!running) return;
            const fatal = FATAL.has(error && error.reason);
            onError(error, { fatal });
            if (fatal) {
                stop();
                return;
            }
            failures += 1;
            next = Math.min(interval * 2 ** failures, maxInterval);
        } finally {
            inFlight = false;
        }
        schedule(next);
    };

    const onVisibility = () => {
        if (running && !doc.hidden && !inFlight) {
            clear();
            run();
        }
    };

    const start = () => {
        if (running) return;
        running = true;
        failures = 0;
        doc.addEventListener("visibilitychange", onVisibility);
        schedule(0);
    };

    const stop = () => {
        running = false;
        clear();
        doc.removeEventListener("visibilitychange", onVisibility);
    };

    return { start, stop };
};

/**
 * The poller of one run: `store.run({ fresh: true })` each tick, the answer to
 * `onUpdate`. A `gone` or `forbidden` run goes to `onGone(error)`, any other
 * failure to `onError(error)`; `isDone(run)` stops it.
 */
export const createRunPoller = ({
    store,
    onUpdate,
    onGone,
    onError,
    isDone,
    ...options
}) =>
    createPoller({
        tick: () => store.run({ fresh: true }),
        onUpdate,
        onError: (error) => {
            if (error && error.reason === "gone") onGone(error);
            else onError(error);
        },
        isDone,
        ...options,
    });
