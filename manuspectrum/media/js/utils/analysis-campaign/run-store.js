import { runStores } from "../measurement-files/run-store";

/**
 * The memo keys the campaign's steps read through `store.keys`. A key is a
 * string, or a function of what the answer depends on. The prefix of a key
 * that a new run state drops is in `CAMPAIGN_RESET_ON`.
 */
export const CAMPAIGN_KEYS = {
    limits: "limits",
    codes: "codes",
    fields: "fields",
    techniques: "techniques",
    settings: "settings",
    manifest: (documentId) => `document:manifest:${documentId}`,
    uploads: "data:uploads",
    stored: "data:stored",
    status: (documentId, projectId) =>
        `data:status:${documentId}|${projectId || ""}`,
    toDecide: "table:to-decide",
    tables: "table:tables",
    targets: "table:targets",
    rows: (query) => `table:rows:${query}`,
    files: (rowId, page) => `table:files:${rowId}:${page}`,
    plan: "create:plan",
    report: "summary:report",
};

export const CAMPAIGN_RESET_ON = ["data:", "table:", "create:", "summary:"];

/** The stores of one campaign page, one per run id, on the campaign's keys. */
export const campaignStores = (api) =>
    runStores(api, { keys: CAMPAIGN_KEYS, resetOn: CAMPAIGN_RESET_ON });
