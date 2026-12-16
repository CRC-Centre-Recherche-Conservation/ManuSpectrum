import { t, tv } from "../i18n";
import { plural } from "./messages";
import { elapsed } from "./run-state";
import { formatLabel } from "./recognised";

/** The history value of the Run step: the run and the client's start time. */
export const runValue = (runId, startedAt) => ({
    run_id: runId,
    started_at: startedAt || null,
});

/** The start time a history value holds, `null` when a tab closed before it was saved. */
export const startedAtOf = (saved) => (saved && saved.started_at) || null;

/**
 * The numbers of the recap, from `summary.planned` and `summary.review`:
 * raw files added, CSV written, new tiles, analyses touched, and the files
 * left out (set aside or without an analysis, a choice: no tone, nothing has
 * failed before the write).
 */
export const recapMetrics = (summary) => {
    const planned = (summary && summary.planned) || {};
    const review = (summary && summary.review) || {};
    return [
        {
            key: "raw",
            value: planned.raw_files || 0,
            label: t("mfRunMetricRaw", "raw files attached"),
            tone: "primary",
        },
        {
            key: "csv",
            value: planned.csv_files || 0,
            label: t("mfRunMetricCsv", "CSV files attached"),
            tone: "primary",
        },
        {
            key: "tiles",
            value: planned.tiles || 0,
            label: t("mfRunMetricTiles", "new file entries"),
            tone: "plain",
        },
        {
            key: "analyses",
            value: planned.analyses || 0,
            label: t("mfRunMetricAnalyses", "analyses updated"),
            tone: "plain",
        },
        {
            key: "aside",
            value: (review.aside || 0) + (review.no_analysis || 0),
            label: t("mfRunMetricAside", "not attached"),
            tone: "plain",
        },
    ];
};

/** « 290 tiles to write on 145 analyses », the left of the rail, from `summary.planned`. */
export const railText = (planned) => {
    const tiles = (planned && planned.tiles) || 0;
    const analyses = (planned && planned.analyses) || 0;
    return tv("mfRunOn", "{tiles} on {analyses}", {
        tiles: plural(
            tiles,
            "mfRunPlanTiles",
            "{n} file entry to attach",
            "{n} file entries to attach",
        ),
        analyses: plural(
            analyses,
            "mfAnalyses",
            "{n} analysis",
            "{n} analyses",
        ),
    });
};

/**
 * The notice for a run that cannot start (`canExecute` refused), with the
 * step to go back to; `null` when it may start or is past the review.
 */
export const blockedNotice = (can) => {
    if (can.ok) return null;
    if (can.reason === "pending") {
        return {
            step: "review",
            text: plural(
                can.n || 0,
                "mfRunPending",
                "{n} file still awaits a decision at the « Review » step: the import cannot start yet.",
                "{n} files still await a decision at the « Review » step: the import cannot start yet.",
            ),
        };
    }
    if (can.reason === "nothing") {
        return {
            step: "review",
            text: t(
                "mfRunNothing",
                "Nothing to attach: every file is excluded or has no analysis. Return to the « Review » step.",
            ),
        };
    }
    return null;
};

/** « N / M tiles », the percentage and the bar width from `writeProgress`. */
export const progressView = (progress) => ({
    line: plural(
        progress.total,
        "mfRunTiles",
        "{done} / {n} file entry",
        "{done} / {n} file entries",
        { done: progress.done },
    ),
    percent: `${progress.percent}%`,
    width: `${progress.percent}%`,
});

/** « N written · K failed », empty when nothing failed. */
export const failureLine = (progress) =>
    progress.failed > 0
        ? plural(
              progress.failed,
              "mfRunFailLine",
              "{done} attached · {n} failed",
              "{done} attached · {n} failed",
              { done: progress.done },
          )
        : "";

/**
 * Said once a run ended with items still unwritten and nothing failed: it was
 * stopped. *sentence* is the `[key, English]` of the text, with `{done}` and
 * `{total}`; a workflow with its own wording gives it.
 */
export const stoppedNote = (
    progress,
    [key, fallback] = [
        "mfRunStopped",
        "The import was stopped: {done} of {total} file entries attached.",
    ],
) =>
    progress.failed === 0 && progress.done < progress.total
        ? tv(key, fallback, {
              done: progress.done,
              total: progress.total,
          })
        : "";

/** True for a run back in `review` that already holds written tiles: a stopped run, whose rest is written by `write` again. */
export const isResume = (phase, progress) =>
    phase === "review" && progress.done > 0;

/** Label of the start button: the rest of a stopped run, else the whole batch. */
export const executeLabel = (resume) =>
    resume
        ? t("mfRunWriteRest", "Import the remaining files")
        : t("mfRunExecute", "Start the import");

/** Time since the start, empty when the start time is unknown. */
export const clockText = (startedAt, now) =>
    startedAt ? elapsed(startedAt, now) : "";

/** The line of the progress box. */
export const statusTitle = ({ phase, stopRequested }) => {
    if (phase !== "writing") return t("mfRunDone", "Import completed");
    return stopRequested
        ? t("mfRunStopping", "Stopping after the current analysis…")
        : t("mfRunWriting", "Attaching the files…");
};

const BADGES = {
    written: ["written", "fa-check", "mfRunBadgeWritten", "Attached"],
    claimed: ["running", "fa-refresh", "mfRunBadgeRunning", "In progress"],
    failed: ["failed", "fa-times", "mfRunBadgeFailed", "Error"],
};

/** `{kind, icon, label}` of the badge of an item state; unknown and waiting states are « Waiting ». */
export const badgeOf = (state) => {
    const [kind, icon, key, fallback] = BADGES[state] || [
        "pending",
        "fa-list",
        "mfRunBadgePending",
        "Waiting",
    ];
    return { kind, icon, label: t(key, fallback) };
};

const SHOWN_STATES = new Set(["prepared", "claimed", "written", "failed"]);

/** The `recent` items of the run as rows `{id, name, badge, detail}`; the detail is the reason of a failure. */
export const recentView = (items) =>
    (items || [])
        .filter((item) => SHOWN_STATES.has(item.state))
        .map((item) => ({
            id: item.id,
            name: item.name,
            badge: badgeOf(item.state),
            detail: item.state === "failed" ? item.error_label || "" : "",
        }));

const BUSY_PHASES = ["writing", "undoing", "preparing"];

/** True while the server works on the run: the poller follows it until then. */
export const isBusy = (phase) => BUSY_PHASES.includes(phase);

/** The start button and the recap show while the run is in `review`. */
export const showRun = (phase) => phase === "review";

/** The progress box shows while the batch writes and once it is written. */
export const showProgress = (phase) =>
    phase === "writing" || phase === "written";

/** « Try again » is offered when a write failed on some item, once the run is back in `review` or `written`. */
export const canRetry = (phase, progress) =>
    progress.failed > 0 && (phase === "written" || phase === "review");

/** The batch is written in full: nothing failed and every planned tile is there. */
export const allWritten = (phase, progress) =>
    phase === "written" &&
    progress.failed === 0 &&
    progress.total > 0 &&
    progress.done >= progress.total;

/** `[format, count]` pairs as lines `{label, count}`; a format the table does not know keeps its name. */
export const formatLines = (formats) =>
    formats.map(([format, count]) => ({
        label: formatLabel(format),
        count,
    }));
