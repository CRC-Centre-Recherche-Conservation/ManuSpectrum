import { phase } from "../measurement-files/run-state";

const EDITABLE = new Set(["collecting", "review"]);
const READABLE = new Set(["review", "writing", "written"]);
const LIVE_ROWS = ["ready", "written", "failed"];

const stateOf = (run) => phase(run);
const live = (state) =>
    state !== null && state !== "gone" && state !== "undone";
const rowsIn = (run) => (run && run.rowTotals && run.rowTotals.total) || 0;
const filesIn = (run) => (run && run.counts && run.counts.total) || 0;

/**
 * Whether a step shows as done, from the flat run (`flat` of `api.js`) or the
 * error of reading it. `document`: the run exists; `data`, `table` and
 * `image`: the run is in `review` or later and holds a row; `create`: it is `written`. A
 * missing run (`gone`), an `undone` one, and any other step complete nothing.
 */
export const stepComplete = (step, run) => {
    const state = stateOf(run);
    if (!live(state)) return false;
    if (step === "document") return true;
    if (step === "data" || step === "table" || step === "image") {
        return READABLE.has(state) && rowsIn(run) > 0;
    }
    if (step === "create") return state === "written";
    return false;
};

/** Whether the person may still change the run: `collecting` or `review`. */
export const editable = (run) => EDITABLE.has(stateOf(run));

/**
 * `{document, project}`: whether each is fixed. Both are once a file is
 * deposited (`counts.total > 0`) or the run left `collecting`.
 */
export const lockOf = (run) => {
    const state = stateOf(run);
    const locked =
        state !== null &&
        state !== "gone" &&
        (state !== "collecting" || filesIn(run) > 0);
    return { document: locked, project: locked };
};

/**
 * The step a state sends a step to, `{step, key}` (`key` names the sentence
 * that says why), or null when *step* can be shown in that state.
 *
 * `collecting`/`preparing`: the table, the image, the creation and the summary
 * go to `data`; `review` without a row sends the table, the image and the
 * creation to `data` (`no_rows`) and the summary to `create`; `writing` the summary to `create`;
 * `undoing` everything but `create` to `create`; `undone` and a missing run
 * (`gone`) everything to `document`. A run not read yet, or a failure that
 * is not a 404, sends nowhere.
 */
export const whereTo = (run, step) => {
    const state = stateOf(run);
    if (state === null) return null;
    if (state === "gone" || state === "undone") {
        return { step: "document", key: state };
    }
    if (state === "collecting" || state === "preparing") {
        return step === "document" || step === "data"
            ? null
            : { step: "data", key: state };
    }
    if (state === "undoing") {
        return step === "create" ? null : { step: "create", key: "undoing" };
    }
    if (step === "summary" && state !== "written") {
        return { step: "create", key: state };
    }
    if (state === "review" && rowsIn(run) === 0) {
        if (step === "table" || step === "image" || step === "create") {
            return { step: "data", key: "no_rows" };
        }
    }
    return null;
};

/**
 * `{done, total, failed, phase, percent}` of the write, from the per-state
 * row counts of the run (`run.rows`): `done` is the rows written, `total` those
 * ready, written or failed (a draft is not part of the write), `phase` the
 * server's `rows` | `files` | null. `percent` is a whole number rounded down.
 */
export const writeProgress = (run) => {
    const counts = (run && run.rows) || {};
    const count = (key) => counts[key] || 0;
    const total = LIVE_ROWS.reduce((sum, key) => sum + count(key), 0);
    const done = count("written");
    return {
        done,
        total,
        failed: count("failed"),
        phase: (run && run.phase) || null,
        percent: total ? Math.min(100, Math.floor((done * 100) / total)) : 0,
    };
};

/**
 * The step a campaign resumes on, from the flat run: `create` while it is
 * written or removed, `summary` once written, `table` for a read run that
 * holds a row; `null` (stay on the first step) otherwise.
 */
export const resumeStep = (run) => {
    const state = stateOf(run);
    if (state === "writing" || state === "undoing") return "create";
    if (state === "written") return "summary";
    if (state === "review" && rowsIn(run) > 0) return "table";
    return null;
};
