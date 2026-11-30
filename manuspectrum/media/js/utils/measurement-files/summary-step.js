import { t, tv } from "../i18n";
import { pathOf } from "./paths";
import { plural } from "./messages";

/**
 * The pill of the hero: a warning when files failed or tiles were kept, a
 * neutral count when files were only set aside or have no analysis (a choice,
 * not a fault), « Done » otherwise.
 */
export const pillOf = (summary, counts) => {
    const review = (summary && summary.review) || {};
    const left = (review.aside || 0) + (review.no_analysis || 0);
    const warning =
        ((counts && counts.failed) || 0) + ((counts && counts.kept) || 0) > 0;
    if (warning) {
        return {
            warning,
            neutral: false,
            label: t("mfSumPillWarn", "With warnings"),
        };
    }
    if (left > 0) {
        return {
            warning,
            neutral: true,
            label: plural(
                left,
                "mfSumPillAside",
                "{n} file not written",
                "{n} files not written",
            ),
        };
    }
    return { warning, neutral: false, label: t("mfSumPillDone", "Done") };
};

/** The metrics of the summary, from `summary.written` and `counts`. */
export const summaryMetrics = (summary, counts) => {
    const written = (summary && summary.written) || {};
    const review = (summary && summary.review) || {};
    return [
        {
            key: "csv",
            value: written.csv_files || 0,
            label: t("mfSumMetricCsv", "CSV written"),
            tone: "primary",
        },
        {
            key: "raw",
            value: written.raw_files || 0,
            label: t("mfSumMetricRaw", "raw files added"),
            tone: "primary",
        },
        {
            key: "analyses",
            value: written.analyses || 0,
            label: t("mfSumMetricAnalyses", "analyses touched"),
            tone: "plain",
        },
        {
            key: "aside",
            value: (review.aside || 0) + (review.no_analysis || 0),
            label: t("mfSumMetricAside", "not written"),
            tone: ((counts && counts.failed) || 0) > 0 ? "warn" : "plain",
        },
        {
            key: "errors",
            value: (counts && counts.failed) || 0,
            label: t("mfSumMetricErrors", "errors"),
            tone: "alert",
        },
    ];
};

/** Rows without an analysis that the batch did not write. */
export const noAnalysisRows = (rows) =>
    rows.filter(
        (row) => row.cause === "no_analysis" && row.decision !== "ready",
    );

/** Rows set aside or failed, apart from those without an analysis. */
export const notWrittenRows = (rows) => {
    const none = new Set(noAnalysisRows(rows));
    return rows.filter(
        (row) =>
            !none.has(row) &&
            (row.decision === "aside" || row.state === "failed"),
    );
};

/** The first *shown* names joined by commas, with an ellipsis when more follow. */
export const namesLine = (names, shown = 4) =>
    names.slice(0, shown).join(", ") + (names.length > shown ? "…" : "");

/**
 * Copies the file names, one path per line, to the clipboard. Resolves to
 * `copied`, or `fallback` when there is no clipboard or it refuses: the
 * caller then selects the text for the visitor to copy.
 */
export const copyList = async (rows, clipboard) => {
    try {
        await clipboard.writeText(rows.map(pathOf).join("\n"));
        return "copied";
    } catch {
        return "fallback";
    }
};

/** The paths as the list shows them (what a fallback selects). */
export const listText = (rows) => rows.map(pathOf).join("\n");

/**
 * « The document now has X complete analyses out of Y (instead of Z) », from
 * `afterLine`; without « instead of » when the count did not change; empty
 * without totals.
 */
export const afterSentence = (line) => {
    if (!line || line.after === undefined) return "";
    if (line.after === line.before) {
        return plural(
            line.after,
            "mfSumAfterSame",
            "The document has {n} complete analysis out of {total}.",
            "The document has {n} complete analyses out of {total}.",
            { total: line.total },
        );
    }
    return plural(
        line.after,
        "mfSumAfter",
        "The document now has {n} complete analysis out of {total} (instead of {before}).",
        "The document now has {n} complete analyses out of {total} (instead of {before}).",
        { total: line.total, before: line.before },
    );
};

/** What « Delete » removes: the tiles this batch added. */
export const deleteNotice = (tiles) =>
    plural(
        tiles,
        "mfSumDeleteNotice",
        "« Delete », at the top right, removes only the {n} tile added by this batch; it keeps and reports those changed by someone else since.",
        "« Delete », at the top right, removes only the {n} tiles added by this batch; it keeps and reports those changed by someone else since.",
    );

/** « Batch finished: <document> ». */
export const heroTitle = (name) =>
    name
        ? tv("mfSumTitle", "Batch finished: {name}", { name })
        : t("mfSumTitleBare", "Batch finished");

/** Why the summary is not final (a run still writing or deleted), with the step to go back to; `null` otherwise. */
export const phaseNote = (phase) => {
    if (phase === "writing") {
        return {
            step: "run",
            text: t(
                "mfSumStillWriting",
                "The batch is still being written. Go back to the « Run » step to follow it.",
            ),
        };
    }
    if (phase === "undoing") {
        return {
            step: null,
            text: t("mfSumUndoing", "This batch is being deleted."),
        };
    }
    if (phase === "undone") {
        return {
            step: null,
            text: t("mfSumUndone", "This batch has been deleted."),
        };
    }
    return null;
};

/**
 * The three links at the foot: the document sheet, its curves in the Data
 * Lab and another batch. `urls` is `{resourceReport, explorer, plugin}`
 * (`arches.urls`); without a document only the new batch is offered.
 */
export const ctaLinks = (documentId, urls) => {
    const again = {
        key: "again",
        eyebrow: t("mfSumCtaContinue", "Continue"),
        label: t("mfSumCtaAgain", "Measurement files of another document"),
        href: urls.plugin("measurement-files-workflow"),
        external: false,
    };
    if (!documentId) return [again];
    return [
        {
            key: "document",
            eyebrow: t("mfSumCtaOpen", "Open"),
            label: t("mfSumCtaDocument", "The document sheet"),
            href: urls.resourceReport + documentId,
            external: true,
        },
        {
            key: "curves",
            eyebrow: t("mfSumCtaSee", "See"),
            label: t("mfSumCtaCurves", "The curves in the Data Lab"),
            href: `${urls.explorer}?doc=${encodeURIComponent(documentId)}`,
            external: true,
        },
        again,
    ];
};
