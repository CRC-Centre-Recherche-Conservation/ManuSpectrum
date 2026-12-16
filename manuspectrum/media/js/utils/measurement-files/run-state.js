const PHASES = new Set([
    "collecting",
    "preparing",
    "review",
    "writing",
    "written",
    "undoing",
    "undone",
]);
const GONE_REASONS = new Set(["gone", "forbidden"]);

/**
 * The phase of the workflow a run, or the error of reading it, stands for.
 *
 * An error with reason `gone` or `forbidden` (the run is not the visitor's or
 * no longer exists) is `gone`; any other error, and a state the server does
 * not name, give `null`: the caller keeps the phase it had.
 */
export const phase = (runOrError) => {
    if (!runOrError) return null;
    if (runOrError instanceof Error) {
        return GONE_REASONS.has(runOrError.reason) ? "gone" : null;
    }
    return PHASES.has(runOrError.state) ? runOrError.state : null;
};

const COMPLETE = {
    document: (p) => p !== "gone",
    files: (p) => ["preparing", "review", "writing", "written"].includes(p),
    review: (p, ready, dirty) =>
        p === "writing" ||
        p === "written" ||
        (p === "review" && ready && !dirty),
    run: (p) => p === "written",
};

/**
 * Whether a step of the workflow shows as done. `readyToWrite` is the
 * server's `ready_to_write` (`GET runs/<id>`); `dirty` is `reviewDirty`.
 * Every step is false once the run is `gone` or `undone`.
 */
export const stepComplete = (
    step,
    { phase: current, readyToWrite = false, dirty = false },
) => {
    if (current === "gone" || current === "undone") return false;
    const rule = COMPLETE[step];
    return rule ? Boolean(rule(current, readyToWrite, dirty)) : false;
};

/**
 * Progress of the read from `counts` and `recent` of `GET runs/<id>`: files
 * prepared or failed against the total, and the name of the file touched last.
 */
export const prepareProgress = (counts, recent) => {
    const total = (counts && counts.total) || 0;
    const done =
        ((counts && counts.prepared) || 0) + ((counts && counts.failed) || 0);
    return {
        done,
        total,
        percent: total ? Math.min(100, Math.floor((done * 100) / total)) : 0,
        lastRead: (recent && recent[0] && recent[0].name) || "",
    };
};

/**
 * Progress of an undo from per-state counts (`counts` of a measurement run,
 * `rows` of a campaign run): `done` is the sum of the *settled* states, `total`
 * those plus what is still `written`; null without anything to undo.
 */
export const undoProgress = (counts, settled = ["removed", "kept"]) => {
    const count = (key) => (counts && counts[key]) || 0;
    const done = settled.reduce((sum, key) => sum + count(key), 0);
    const total = done + count("written");
    if (!total) return null;
    return {
        done,
        total,
        percent: Math.min(100, Math.floor((done * 100) / total)),
    };
};

/** `n` of `total` as a CSS percentage with two decimals; 0% for an empty total. */
export const pct = (n, total) =>
    `${(total ? (n * 100) / total : 0).toFixed(2)}%`;

/**
 * The segments of the status bar from `summary.review`: counts, their sum
 * and each one's share of it as a string such as `"50.00%"`.
 */
export const reviewBar = (review) => {
    const ready = review.ready || 0;
    const toDecide = review.to_decide || 0;
    const noAnalysis = review.no_analysis || 0;
    const aside = review.aside || 0;
    const total = ready + toDecide + noAnalysis + aside;
    return {
        ready,
        toDecide,
        noAnalysis,
        aside,
        total,
        widths: {
            ready: pct(ready, total),
            toDecide: pct(toDecide, total),
            noAnalysis: pct(noAnalysis, total),
            aside: pct(aside, total),
        },
    };
};

/** Files still to decide in a `review` count: those to decide and those without an analysis. */
export const toDecideCount = (review) =>
    ((review && review.to_decide) || 0) + ((review && review.no_analysis) || 0);

/**
 * The line under the bar: files still to decide (`decide`, counting those
 * without an analysis), else the review is complete (`done`). Nothing in a
 * read-only review, nor before a file is read.
 */
export const nextHint = (review, readOnly) => {
    if (readOnly) return null;
    const noAnalysis = review.no_analysis || 0;
    const n = toDecideCount(review);
    if (n > 0) return { kind: "decide", n, noAnalysis };
    return review.ready || review.aside ? { kind: "done" } : null;
};

/**
 * Progress of the write: `done` and `total` count tiles (`summary.written`
 * against `summary.planned`), `failed` the items in state `failed`
 * (`counts.failed`). `percent` is an integer, rounded down.
 */
export const writeProgress = (summary, counts) => {
    const done = (summary.written && summary.written.tiles) || 0;
    const total = (summary.planned && summary.planned.tiles) || 0;
    return {
        done,
        total,
        percent: total ? Math.min(100, Math.floor((done * 100) / total)) : 0,
        failed: (counts && counts.failed) || 0,
    };
};

/**
 * Whether « Write » is allowed. The pending rule is the server's
 * `ready_to_write`; `n` counts the files still to decide.
 */
export const canExecute = ({ phase: current, readyToWrite, summary }) => {
    if (current !== "review") return { ok: false, reason: "phase" };
    if (!readyToWrite) {
        const review = (summary && summary.review) || {};
        return {
            ok: false,
            reason: "pending",
            n: toDecideCount(review),
        };
    }
    if (!(summary && summary.planned && summary.planned.tiles > 0)) {
        return { ok: false, reason: "nothing" };
    }
    return { ok: true };
};

const journalOf = (last) => (last ? last.journal : 0);
const idOf = (last) => (last ? last.id : null);

/**
 * Whether the decisions differ from the ones last saved. `saved` is
 * `{journal, last_id}` taken from `last_action` at the last save; `last` is
 * the current `last_action` (`null` when the log is empty). The id is
 * compared as well as the length: undoing then deciding again keeps the
 * length and changes the id.
 */
export const reviewDirty = (saved, last) =>
    journalOf(last) !== saved.journal || idOf(last) !== saved.last_id;

/**
 * How many undos the footer « Annuler » runs to come back to the saved
 * decisions: the entries added since the save. Zero when the log is no longer
 * than at the save (entries below it cannot be restored).
 */
export const resetPlan = (saved, last) =>
    Math.max(journalOf(last) - saved.journal, 0);

/**
 * True when `resetPlan` undos cannot restore the saved decisions: the log
 * is shorter than at the save, or as long with another newest entry, or
 * longer with a newest entry older than the saved one. The caller reads
 * `last_action` again after the undos to be sure.
 */
export const resetLeavesChanges = (saved, last) => {
    const journal = journalOf(last);
    if (journal < saved.journal) return true;
    if (journal === saved.journal) return idOf(last) !== saved.last_id;
    return (
        saved.last_id !== null &&
        idOf(last) !== null &&
        last.id <= saved.last_id
    );
};

const two = (n) => String(n).padStart(2, "0");

/** Time since `startedAt` (ISO string) at `now` (ms): `mm:ss`, `h:mm:ss` from one hour. */
export const elapsed = (startedAt, now) => {
    const seconds = Math.max(
        Math.floor((now - Date.parse(startedAt)) / 1000) || 0,
        0,
    );
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = seconds % 60;
    return h ? `${h}:${two(m)}:${two(s)}` : `${two(m)}:${two(s)}`;
};
