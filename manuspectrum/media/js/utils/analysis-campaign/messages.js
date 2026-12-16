import { t, tv } from "../i18n";
import { errorText, plural } from "../measurement-files/messages";
import { stagingDays } from "../measurement-files/reference";
import { undoProgress } from "../measurement-files/run-state";

const MODELS = {
    analysis: "analyses",
    sample: "samples",
    component: "components",
};

/**
 * `{analyses, samples, components}`: the resources a written campaign created,
 * from `resources` of `GET runs/<id>/report` (an Analysis it only completed is
 * not one of them).
 */
export const createdCounts = (resources) => {
    const counts = { analyses: 0, samples: 0, components: 0 };
    for (const resource of resources || []) {
        const key = MODELS[resource.model];
        if (key && resource.action === "created") counts[key] += 1;
    }
    return counts;
};

const analysesOf = (n) =>
    plural(n, "mfAnalyses", "{n} analysis", "{n} analyses");
const samplesOf = (n) => plural(n, "acSamples", "{n} sample", "{n} samples");
const componentsOf = (n) =>
    plural(n, "acComponents", "{n} component", "{n} components");

/**
 * The confirmation of « Delete » for a run (`campaignRead.run`): nothing
 * written yet, what a written campaign created (`run.created`), or, when its
 * resources are not listed (a stopped campaign in `review`), the rows written
 * so far (`run.rows.written`).
 */
export const deleteWarning = (run) => {
    if (run && run.state === "undone") {
        return t(
            "acDeleteUndone",
            "This campaign is already deleted: « Delete » removes it from your unfinished workflows.",
        );
    }
    const written = (run && run.rows && run.rows.written) || 0;
    if (run && run.created) {
        return tv(
            "acDeleteWritten",
            "« Delete » removes what this campaign created and nobody has modified since: {analyses}, {samples}, {components}. Anything modified since is kept and listed.",
            {
                analyses: analysesOf(run.created.analyses),
                samples: samplesOf(run.created.samples),
                components: componentsOf(run.created.components),
            },
        );
    }
    if (written > 0) {
        return tv(
            "acDeleteWrittenRows",
            "« Delete » removes what this campaign created and nobody has modified since: {analyses} recorded so far, with their samples and components. Anything modified since is kept and listed.",
            { analyses: analysesOf(written) },
        );
    }
    return t(
        "acDeleteNothingWritten",
        "Nothing has been recorded yet: « Delete » abandons this campaign and empties its upload area.",
    );
};

const keptText = (item) => {
    if (item.kind === "manifest") {
        const of = item.name
            ? tv("acUndoKeptManifest", "Images of {name}", { name: item.name })
            : t("acUndoKeptManifestAny", "Images");
        return `${of} (${item.label})`;
    }
    return item.name ? `${item.name} (${item.label})` : item.label;
};

const keptList = (kept) => kept.map(keptText).join(", ");

/**
 * The lines of the undo report (`report` of `GET runs/<id>/report`,
 * `{removed, kept, failed}`): one per non-zero count of what was removed
 * (analyses, samples, components, the additions to existing records, image
 * manifests, files),
 * one for what was kept, naming each item and why, one for the failures.
 */
export const undoReportLines = (report) => {
    const removed = (report && report.removed) || {};
    const kept = (report && report.kept) || [];
    const failed = (report && report.failed) || 0;
    const additions = (removed.tiles || 0) + (removed.fills || 0);
    const lines = [];
    if (removed.analyses > 0) {
        lines.push(
            plural(
                removed.analyses,
                "acUndoAnalyses",
                "{n} analysis removed",
                "{n} analyses removed",
            ),
        );
    }
    if (removed.samples > 0) {
        lines.push(
            plural(
                removed.samples,
                "acUndoSamples",
                "{n} sample removed",
                "{n} samples removed",
            ),
        );
    }
    if (removed.components > 0) {
        lines.push(
            plural(
                removed.components,
                "acUndoComponents",
                "{n} component removed",
                "{n} components removed",
            ),
        );
    }
    if (additions > 0) {
        lines.push(
            plural(
                additions,
                "acUndoAdditions",
                "{n} addition to an existing record removed",
                "{n} additions to existing records removed",
            ),
        );
    }
    if (removed.manifests > 0) {
        lines.push(
            plural(
                removed.manifests,
                "acUndoManifests",
                "{n} image manifest removed",
                "{n} image manifests removed",
            ),
        );
    }
    if (removed.files > 0) {
        lines.push(
            plural(
                removed.files,
                "acUndoFiles",
                "{n} file removed",
                "{n} files removed",
            ),
        );
    }
    if (kept.length > 0) {
        lines.push(
            plural(
                kept.length,
                "acUndoKept",
                "{n} item kept: {list}",
                "{n} items kept: {list}",
                { list: keptList(kept) },
            ),
        );
    }
    if (failed > 0) {
        lines.push(
            plural(
                failed,
                "mfUndoFailed",
                "{n} addition could not be removed",
                "{n} additions could not be removed",
            ),
        );
    }
    return lines;
};

const reportOf = async (api, runId) => {
    try {
        const answer = await api.report(runId);
        return (answer && answer.report) || null;
    } catch (error) {
        if (error && error.reason === "busy") return null;
        throw error;
    }
};

/**
 * The text of a refusal, the measurement files' one except for the client
 * code `gone`, which names the campaign.
 */
export const campaignErrorText = (errorOrRow) => {
    const source =
        errorOrRow && typeof errorOrRow === "object"
            ? errorOrRow
            : { reason: errorOrRow };
    if (source.reason === "gone" && !source.message && !source.label) {
        return t(
            "acReasonGone",
            "This campaign no longer exists on the server.",
        );
    }
    return errorText(errorOrRow);
};

/** « Delete » failed to remove everything: the campaign is kept. */
export const undoFailedText = () =>
    t(
        "acDeleteFailed",
        "Some items could not be removed. The campaign is kept: use « Delete » again to retry.",
    );

/** The sentences of the « Delete » sequence, worded for a campaign (`read.texts`). */
const deleteTexts = {
    gone: () =>
        tv(
            "acDeleteGoneDays",
            "This campaign no longer exists on the server (deleted after {days} days without activity, or from another tab). Only this workflow will be deleted.",
            { days: stagingDays() },
        ),
    noBatch: () =>
        t(
            "acDeleteNoCampaign",
            "This workflow has not started a campaign yet. Only this workflow will be deleted.",
        ),
    busy: (phase) =>
        phase === "writing"
            ? t(
                  "acBusyWriting",
                  "The campaign is being created: wait for the end or stop it first.",
              )
            : t(
                  "acBusyPreparing",
                  "The files are being read: wait for the end.",
              ),
    undoing: () => t("acDeleteUndoing", "Removing what this campaign created…"),
    undoingProgress: (progress) =>
        tv(
            "acDeleteProgress",
            "Removing what this campaign created… {done} / {n} ({percent} %)",
            {
                done: progress.done,
                n: progress.total,
                percent: progress.percent,
            },
        ),
    undoSlow: () =>
        t(
            "acDeleteSlow",
            "The removal is taking longer than expected. The campaign is kept: use « Delete » again later to check it.",
        ),
    undoFailed: undoFailedText,
    error: campaignErrorText,
};

/**
 * How the shared « Delete » sequence (`measurement-files/delete-batch`) reads
 * a campaign: the run carries `created` once it is written; the report is
 * fetched while the run is `undoing` or `undone` (the `undo` answer holds the
 * state only), none before; a report that is not ready counts as none.
 */
export const campaignRead = {
    run: async (api, runId) => {
        const run = await api.run(runId);
        if (!run || run.state !== "written") return run;
        try {
            const answer = await api.report(runId);
            const resources =
                answer && answer.report && answer.report.resources;
            return resources
                ? { ...run, created: createdCounts(resources) }
                : run;
        } catch (error) {
            if (error && error.reason === "gone") throw error;
            return run;
        }
    },
    report: (api, runId, answer) =>
        answer && (answer.state === "undoing" || answer.state === "undone")
            ? reportOf(api, runId)
            : null,
    texts: deleteTexts,
    warning: deleteWarning,
    lines: (report) =>
        report && report.kept && report.kept.length > 0
            ? undoReportLines(report)
            : [],
    failed: (report) => Boolean(report && report.failed > 0),
    progress: (run) => undoProgress(run && run.rows, ["undone", "kept"]),
};

/** « {recognised} columns recognised out of {total} »; a table none of whose columns is known says what that means. */
export const columnsSentence = (recognised, total) =>
    recognised === 0 && total > 0
        ? t(
              "acResultNoColumn",
              "No known column: this file is not a table of measurements or the campaign's table to fill in",
          )
        : tv(
              "acResultColumns",
              "{recognised} columns recognised out of {total}",
              { recognised, total },
          );
