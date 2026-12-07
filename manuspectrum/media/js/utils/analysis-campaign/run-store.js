import { createRunStore } from "../measurement-files/run-store";

/** The prefix of every key of a list of files (`CAMPAIGN_KEYS.files`). */
export const FILES_PREFIX = "files:";
const ROWS_PREFIX = "table:rows:";
const MANIFEST_PREFIX = "document:manifest:";
const PAGES_PREFIX = "document:pages:";

/**
 * The memo keys the campaign's steps read through `store.keys`. A key is a
 * string, or a function of what the answer depends on. The prefix of a key
 * that a new run state drops is in `CAMPAIGN_RESET_ON`. `files(list, page)`
 * is one list of files, `list` one of `all`, `unplaced`, `aside` and `page` a
 * page number or `all` (every page in one array).
 */
export const CAMPAIGN_KEYS = {
    limits: "limits",
    codes: "codes",
    fields: "fields",
    techniques: "techniques",
    settings: "settings",
    manifest: (documentId) => `${MANIFEST_PREFIX}${documentId}`,
    pages: (documentId) => `${PAGES_PREFIX}${documentId}`,
    uploads: "data:uploads",
    stored: "data:stored",
    status: (documentId, projectId) =>
        `data:status:${documentId}|${projectId || ""}`,
    toDecide: "table:to-decide",
    tables: "table:tables",
    targets: "table:targets",
    rows: (query) => `${ROWS_PREFIX}${query}`,
    files: (list, page) => `${FILES_PREFIX}${list}:${page}`,
    plan: "create:plan",
    report: "summary:report",
};

export const CAMPAIGN_RESET_ON = [
    "data:",
    "table:",
    FILES_PREFIX,
    "create:",
    "summary:",
];

const RUN_READS = [
    "data:",
    FILES_PREFIX,
    ROWS_PREFIX,
    CAMPAIGN_KEYS.toDecide,
    CAMPAIGN_KEYS.tables,
    "create:",
    "summary:",
];
const WITH_TARGETS = [...RUN_READS, CAMPAIGN_KEYS.targets];

/**
 * What a call of the campaign's client that writes makes stale in the store,
 * by method: the reads a run holds (deposit, files, rows, decisions, tables,
 * plan, report) after any change to the run; the Document's Components and
 * Samples (`targets`) after a call that may move the run to another Document
 * or create or remove Samples; the personal settings after a decision (it
 * remembers its choice) or `forgetSetting`; the dictionary after `saveCode` /
 * `deleteCode`. Reference data (`limits`, `fields`, `techniques`) and the
 * manifest and the pages of a Document are stale only after `attachManifest`. Every write but
 * `forgetSetting` also makes the cached run stale (see `guarded`).
 */
export const WRITE_DROPS = {
    createRun: WITH_TARGETS,
    setOptions: RUN_READS,
    uploadFiles: RUN_READS,
    prepare: RUN_READS,
    decideFiles: RUN_READS,
    addRow: RUN_READS,
    setCell: RUN_READS,
    setCells: RUN_READS,
    deleteRow: RUN_READS,
    place: RUN_READS,
    attachManifest: [MANIFEST_PREFIX, PAGES_PREFIX],
    decide: [...RUN_READS, CAMPAIGN_KEYS.settings],
    write: WITH_TARGETS,
    retry: WITH_TARGETS,
    undo: WITH_TARGETS,
    stop: WITH_TARGETS,
    publish: RUN_READS,
    saveCode: [...RUN_READS, CAMPAIGN_KEYS.codes],
    deleteCode: [...RUN_READS, CAMPAIGN_KEYS.codes],
    forgetSetting: [CAMPAIGN_KEYS.settings],
    forgetWorkflow: WITH_TARGETS,
};

/**
 * A client whose write methods (`WRITE_DROPS`) drop what they make stale in
 * *store* once they settle, answered or refused: a refused write may still
 * have changed the run. Every one of them but `forgetSetting` (the personal
 * settings) also forgets the run `store.run()` cached.
 */
const guarded = (api, store) => {
    const out = { ...api };
    for (const [method, prefixes] of Object.entries(WRITE_DROPS)) {
        if (typeof api[method] !== "function") continue;
        out[method] = async (...args) => {
            try {
                return await api[method](...args);
            } finally {
                store.drop(...prefixes);
                if (method !== "forgetSetting") store.forgetRun();
            }
        };
    }
    return out;
};

/**
 * The stores of one campaign page, one per run id, on the campaign's keys.
 * `store.api` is the client of the page with its writes guarded: no step
 * drops what another step memoised.
 */
export const campaignStores = (api) => {
    const stores = new Map();
    return (runId) => {
        const key = String(runId);
        if (!stores.has(key)) {
            const client = {};
            const store = createRunStore({
                api: client,
                runId,
                keys: CAMPAIGN_KEYS,
                resetOn: CAMPAIGN_RESET_ON,
            });
            Object.assign(client, guarded(api, store));
            stores.set(key, store);
        }
        return stores.get(key);
    };
};

/**
 * The store a campaign step uses: the page's (`params.runStore`) or, for a
 * step rendered on its own, one built on `makeApi()`.
 */
export const campaignStoreFor = (params, runId, makeApi) =>
    params && typeof params.runStore === "function"
        ? params.runStore(runId)
        : campaignStores(makeApi())(runId);
