export const RUN_FRESH_MS = 2000;

export const KEYS = {
    limits: "limits",
    uploads: "uploads",
    stored: "stored",
    codes: "codes",
    status: (documentId, projectId) =>
        `status:${documentId}|${projectId || ""}`,
    causes: "review:causes",
    analyses: "review:analyses",
    table: (query) => `review:table:${query}`,
    allItems: "review:all",
    pending: "review:pending",
    ready: "review:ready",
    last: "review:last",
    decisions: "review:decisions",
};

const RESET_ON_NEW_STATE = ["uploads", "stored", "status:", "review:"];

/**
 * What is known about one run, shared by the steps that show it.
 *
 * `memo(key, load)` asks once per key and hands the same promise to every
 * caller; a rejected load is forgotten. `put` sets a value without asking,
 * `drop(...prefixes)` forgets every key starting with a prefix. `run()` serves
 * the last run read less than `RUN_FRESH_MS` ago unless `fresh`, and shares
 * the newest call between concurrent readers; `fresh` always starts its own
 * (a call already in flight may have been sent before the change the caller
 * just made). A read is numbered when its request is sent. An answer older
 * than the last one applied, or landing while a newer request is in flight,
 * is not cached (its caller still receives the newest cached run when one is
 * newer). A run whose `state` differs from the previous one drops the keys
 * the state changes (uploads, stored files, statuses, the review).
 * `reserve()` numbers a read made elsewhere before it is sent and
 * `seed(run, seq)` records its answer under that number (without `seq`, the
 * run is numbered now). `forgetRun()` empties the cache and cuts every
 * request sent so far: the next `run()` starts a new one.
 *
 * `keys` is the table of memo keys the steps read through `store.keys` (the
 * measurement table by default), `resetOn` the prefixes a new state drops.
 *
 * Holds no Knockout and no step logic: one store per run id, created by the
 * workflow plugin.
 */
export const createRunStore = ({
    api,
    runId,
    now = () => Date.now(),
    keys = KEYS,
    resetOn = RESET_ON_NEW_STATE,
}) => {
    const memos = new Map();
    let cached = null;
    let cachedAt = 0;
    let inFlight = null;
    let lastState;
    let counter = 0;
    let appliedSeq = 0;

    const drop = (...prefixes) => {
        for (const key of [...memos.keys()]) {
            if (prefixes.some((prefix) => key.startsWith(prefix)))
                memos.delete(key);
        }
    };

    const apply = (run, seq) => {
        if (seq < appliedSeq) return cached || run;
        if (seq < counter) return run;
        appliedSeq = seq;
        if (run && run.state !== lastState) {
            if (lastState !== undefined) drop(...resetOn);
            lastState = run.state;
        }
        cached = run;
        cachedAt = now();
        return run;
    };

    const reserve = () => ++counter;

    const seed = (run, seq = ++counter) => apply(run, seq);

    const run = ({ fresh = false } = {}) => {
        if (!fresh && cached && now() - cachedAt < RUN_FRESH_MS) {
            return Promise.resolve(cached);
        }
        if (fresh || !inFlight) {
            const seq = ++counter;
            const request = api
                .run(runId)
                .then((answer) => apply(answer, seq))
                .finally(() => {
                    if (inFlight === request) inFlight = null;
                });
            inFlight = request;
        }
        return inFlight;
    };

    const memo = (key, load) => {
        if (!memos.has(key)) {
            const promise = Promise.resolve()
                .then(load)
                .catch((error) => {
                    if (memos.get(key) === promise) memos.delete(key);
                    throw error;
                });
            memos.set(key, promise);
        }
        return memos.get(key);
    };

    const put = (key, value) => {
        memos.set(key, Promise.resolve(value));
    };

    const forgetRun = () => {
        cached = null;
        inFlight = null;
        appliedSeq = ++counter;
    };

    return {
        api,
        runId,
        keys,
        run,
        memo,
        put,
        drop,
        reserve,
        seed,
        forgetRun,
    };
};

/**
 * The stores of one workflow page, one per run id, created on first use.
 * Handed to the steps as the function `runStore(runId)`.
 */
export const runStores = (api, options = {}) => {
    const stores = new Map();
    return (runId) => {
        const key = String(runId);
        if (!stores.has(key)) {
            stores.set(key, createRunStore({ api, runId, ...options }));
        }
        return stores.get(key);
    };
};

/**
 * The store a step uses: the workflow's (`params.runStore`) or, for a step
 * rendered on its own, a private one.
 */
export const storeFor = (params, runId, makeApi) =>
    params && typeof params.runStore === "function"
        ? params.runStore(runId)
        : createRunStore({ api: makeApi(), runId });
