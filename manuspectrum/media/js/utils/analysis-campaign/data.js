import { t, tv } from "../i18n";
import { plural, readProgressLine } from "../measurement-files/messages";
import { prepareProgress } from "../measurement-files/run-state";
import { newFiles } from "./files";
import { editable } from "./run";

const total = (run) => (run && run.counts && run.counts.total) || 0;

/**
 * What the step shows for the flat run (`null` when it could not be read):
 * `gone` (deleted, removed or unreadable), `closed` (being written, written,
 * being removed), `reading`, `empty` and `received` (still collecting),
 * `nothing` (read, no row built) or `read`.
 */
export const stepView = (run) => {
    const state = run && run.state;
    if (!state || state === "undone") return "gone";
    if (["writing", "written", "undoing"].includes(state)) return "closed";
    if (state === "preparing") return "reading";
    if (state === "collecting") return total(run) ? "received" : "empty";
    const rows = (run.rowTotals && run.rowTotals.total) || 0;
    return rows ? "read" : "nothing";
};

const CLOSED = {
    writing: [
        "acClosedWriting",
        "The campaign is being created: this step can no longer be modified.",
    ],
    written: [
        "acClosedWritten",
        "The campaign has been created: this step can no longer be modified.",
    ],
    undoing: [
        "acClosedUndoing",
        "The campaign is being deleted: this step can no longer be modified.",
    ],
    undone: ["acClosedUndone", "This campaign has been deleted."],
};

/** The sentence for a run the step can no longer change, `""` for any other phase. */
export const closedNote = (phase) =>
    Object.prototype.hasOwnProperty.call(CLOSED, phase)
        ? t(CLOSED[phase][0], CLOSED[phase][1])
        : "";

/**
 * `{step, text}`, the step to go to from a step this phase closes, `null`
 * while the step is open: the creation step shows a run being written, written
 * or removed; a run that is gone or removed sends back to the document.
 */
export const stepLink = (phase) => {
    if (["writing", "written", "undoing"].includes(phase)) {
        return {
            step: "create",
            text: t("acGoCreate", "Go to « Review and create »"),
        };
    }
    if (phase === "undone" || phase === "gone") {
        return {
            step: "document",
            text: t("acGoDocument", "Go to « Document »"),
        };
    }
    return null;
};

/** « N files received » for a run that is still collecting. */
export const receivedLine = (run) =>
    plural(total(run), "acReceived", "{n} file received", "{n} files received");

/** « Reading N files on the server… », the one thing the run says while it is read. */
export const readingLine = (run) =>
    plural(
        total(run),
        "acReading",
        "Reading {n} file on the server…",
        "Reading {n} files on the server…",
    );

/**
 * How far the reading is, `{text, percent}` (« Reading: 2 / 5 files »), or
 * `null` when the run carries no `progress` or no file to count: the bar then
 * stays indeterminate.
 */
export const readingProgress = (run) => {
    const counts = run && run.progress;
    if (!counts || !counts.total) return null;
    const progress = prepareProgress(counts);
    return { text: readProgressLine(progress), percent: progress.percent };
};

/** The sentence for a reading that failed (`""` when none did): the server's, else the page's own. */
export const buildFailure = (run) => {
    if (!run || !run.build_failed) return "";
    return (
        run.build_failed_label ||
        t("acBuildFailed", "Reading failed: start reading the files again.")
    );
};

/**
 * The button that starts a reading, `{text}`, or `null` when none applies:
 * files received in `collecting`, files deposited since the last reading
 * (*read*) or a failed reading in `review`.
 */
export const readButton = (run, read) => {
    if (!run) return null;
    if (run.state === "collecting") {
        return total(run) ? { text: t("acReadFiles", "Read the files") } : null;
    }
    if (run.state !== "review") return null;
    if (run.build_failed) {
        return { text: t("acReadAgain", "Read the files again") };
    }
    return newFiles(run, read)
        ? { text: t("acReadNew", "Read the new files") }
        : null;
};

/** « N new files wait to be read », for the files deposited since the last reading. */
export const newFilesLine = (run, read) =>
    plural(
        newFiles(run, read),
        "acNewFiles",
        "{n} new file has not been read yet.",
        "{n} new files have not been read yet.",
    );

/** The history value of the step: the run, the files it held and the rows it built when it was read. */
export const dataValue = (run, rows) => ({
    run_id: run.id,
    files: total(run),
    rows,
});

/** The sentence under the checkbox of a question: where its answer will be kept. */
export const keptHint = (remember = false) =>
    remember
        ? t(
              "acKeptHintRemembered",
              "This answer applies to this campaign and is also saved in your settings.",
          )
        : t("acKeptHintOnly", "This answer applies to this campaign only.");

/** « N points to decide » or « Nothing to decide ». */
export const toDecideLine = (n) =>
    n
        ? plural(
              n,
              "acToDecide",
              "{n} point to resolve",
              "{n} points to resolve",
          )
        : t("acNothingToDecide", "No point to resolve");

/**
 * « N positions in the export », from `GET pages` (`export: {zones, matched}`):
 * the positions an Annotate-On export gave and, when some name another
 * document's image, how many land on a page of this one. Null without a
 * position.
 */
export const exportLine = (pages) => {
    const found = pages && pages.export;
    const zones = (found && found.zones) || 0;
    if (zones <= 0) return null;
    const line = plural(
        zones,
        "acExportZones",
        "{n} position in the export",
        "{n} positions in the export",
    );
    const matched = found.matched || 0;
    return matched === zones
        ? line
        : tv(
              "acExportMatched",
              "{line}, {matched} on a page of this document",
              {
                  line,
                  matched,
              },
          );
};

/**
 * Whether « Download the table to fill in » is offered: while the run is open
 * to changes, blank before any reading and pre-filled after.
 */
export const canDownloadTable = (run) => editable(run);
