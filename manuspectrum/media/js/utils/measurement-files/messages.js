import arches from "arches";

import { t, tv, isSingular } from "../i18n";
import { stagingDays } from "./reference";

/**
 * `{n}` text in the active language: `key + "One"` when the language uses its
 * singular form for `n` (French also for 0), `key` otherwise. `one` and
 * `other` are the English fallbacks; `vars` fills the other placeholders.
 */
export const plural = (n, key, one, other, vars = {}) => {
    const singular = isSingular(n, arches.activeLanguage);
    return singular
        ? tv(`${key}One`, one, { ...vars, n })
        : tv(key, other, { ...vars, n });
};

/** « Reading: {done} / {n} files » from `prepareProgress` (`run-state`). */
export const readProgressLine = (progress) =>
    plural(
        progress.total,
        "mfReadProgress",
        "Reading: {done} / {n} file",
        "Reading: {done} / {n} files",
        { done: progress.done },
    );

/**
 * The codes the page words itself, because no server answer carries them: a
 * request that never got one (`network`, `bad_response`), a session or batch
 * that is gone (`forbidden`, `gone`) and an upload cut by leaving the step
 * (`step_left`). Every other refusal comes with its text (`message` of an
 * error, `label` of a rejected or skipped row);
 * `tests/test_measurement_reason_codes.py` checks this block.
 */
export const CLIENT_CODES = {
    step_left: [
        "mfReasonStepLeft",
        "Leaving this step stopped the upload: the files below were not sent.",
    ],
    network: ["mfReasonNetwork", "The server could not be reached."],
    forbidden: [
        "mfReasonForbidden",
        "Your session has expired: sign in again.",
    ],
    gone: ["mfReasonGone", "This import no longer exists on the server."],
    bad_response: [
        "mfReasonBadResponse",
        "The server's answer could not be read.",
    ],
};

/**
 * The text of a refusal: the server's `message` (an `ApiError`), else the
 * `label` of a rejected or skipped row, else the page's own text for a client
 * code (a bare code is accepted), else a fallback naming the code.
 */
export const errorText = (errorOrRow) => {
    const source =
        errorOrRow && typeof errorOrRow === "object"
            ? errorOrRow
            : { reason: errorOrRow };
    const wordedByServer =
        !(source instanceof Error) || source.name === "ApiError";
    if (wordedByServer && source.message) return source.message;
    if (source.label) return source.label;
    const code = source.reason;
    const entry = Object.prototype.hasOwnProperty.call(CLIENT_CODES, code)
        ? CLIENT_CODES[code]
        : null;
    return entry
        ? t(entry[0], entry[1])
        : tv("mfErrorUnknown", "The server refused the request ({code}).", {
              code: code ?? "",
          });
};

/** Texts of refusals the page raises itself, with no server answer to carry them. */
export const notInReviewText = () =>
    t("mfReasonRunNotInReview", "The import is not at the « Review » step.");

export const tooLargeText = () =>
    t("mfReasonTooLarge", "The file is too large.");

export const unreadableText = () =>
    t("mfUnreadable", "Some files could not be read on your computer.");

export const notEditableText = () =>
    t("mfReasonNotEditable", "You cannot edit this analysis.");

/** The batch is busy: `phase` is `writing` or `preparing`. */
export const busyText = (phase) =>
    phase === "writing"
        ? t(
              "mfReasonWriting",
              "The import is in progress: wait for the end or stop it first.",
          )
        : t(
              "mfReasonPreparing",
              "The import is being prepared: wait for the end or stop it first.",
          );

const writtenCount = (written) =>
    ((written && written.raw_files) || 0) +
    ((written && written.csv_files) || 0);

/**
 * The confirmation of « Supprimer » for a run (`GET runs/<id>`): what the
 * batch added, or that nothing was written yet.
 */
export const deleteWarning = (run) => {
    const written = (run && run.summary && run.summary.written) || {};
    if (!writtenCount(written)) {
        return t(
            "mfDeleteNothingWritten",
            "Nothing has been attached to the analyses yet: only the uploaded files and your decisions will be deleted.",
        );
    }
    return tv(
        "mfDeleteWritten",
        "This import added {raw} and {csv}: only these will be removed. The analyses, their earlier files and everything not added here remain unchanged. An addition modified since by someone else is kept and reported.",
        {
            raw: plural(
                written.raw_files || 0,
                "mfRawFiles",
                "{n} raw file",
                "{n} raw files",
            ),
            csv: plural(
                written.csv_files || 0,
                "mfCsvFiles",
                "{n} CSV file",
                "{n} CSV files",
            ),
        },
    );
};

/** Confirmation text when the run no longer exists on the server. */
export const goneText = () =>
    tv(
        "mfDeleteGoneDays",
        "This import no longer exists on the server (deleted after {days} days without activity, or from another tab). Only this workflow will be deleted.",
        { days: stagingDays() },
    );

/** How long the deposit keeps the files of a batch. */
export const stayText = () =>
    tv(
        "mfStaysInDeposit",
        "These files are kept in the upload area for {days} days.",
        {
            days: stagingDays(),
        },
    );

/** Shown when the workflow never created a batch (its first step was not saved). */
export const noBatchText = () =>
    t(
        "mfDeleteNoBatch",
        "This workflow has not started an import yet. Only this workflow will be deleted.",
    );

/** Shown when the undo takes longer than the page waits for. */
export const undoSlowText = () =>
    t(
        "mfDeleteSlow",
        "The removal is taking longer than expected. The workflow is kept: use « Delete » again later to check it.",
    );

/** Shown while the undo of a written batch runs. */
export const undoingText = () =>
    t("mfDeleteUndoing", "Removing what this import added…");

/** The same, with the share undone: « … 40 / 144 (28 %) », from `undoProgress`. */
export const undoingProgressText = (progress) =>
    tv(
        "mfDeleteProgress",
        "Removing what this import added… {done} / {n} ({percent} %)",
        {
            done: progress.done,
            n: progress.total,
            percent: progress.percent,
        },
    );

/** Shown when the undo ended with additions it could not remove. */
export const undoFailedText = () =>
    t(
        "mfDeleteFailed",
        "Some additions could not be removed. The workflow is kept: use « Delete » again to retry.",
    );

const listOf = (kept) =>
    kept
        .map((item) =>
            item.label ? `${item.name} (${item.label})` : item.name,
        )
        .join(", ");

/**
 * The lines of the undo report (`report` of `GET runs/<id>`): one per
 * non-zero count of `removed`, `already_gone`, `kept_modified`,
 * `not_editable` and `failed`; the kept ones name each file and its analysis.
 */
export const undoReportLines = (report) => {
    const lines = [];
    const removed = report.removed || 0;
    const gone = report.already_gone || 0;
    const modified = report.kept_modified || [];
    const locked = report.not_editable || [];
    const failed = report.failed || 0;
    if (removed > 0) {
        lines.push(
            plural(
                removed,
                "mfUndoRemoved",
                "{n} addition removed",
                "{n} additions removed",
            ),
        );
    }
    if (gone > 0) {
        lines.push(
            plural(
                gone,
                "mfUndoAlreadyGone",
                "{n} addition was already gone",
                "{n} additions were already gone",
            ),
        );
    }
    if (modified.length > 0) {
        lines.push(
            plural(
                modified.length,
                "mfUndoKeptModified",
                "{n} addition modified since and kept: {list}",
                "{n} additions modified since and kept: {list}",
                { list: listOf(modified) },
            ),
        );
    }
    if (locked.length > 0) {
        lines.push(
            plural(
                locked.length,
                "mfUndoNotEditable",
                "{n} addition kept: you cannot edit its analysis: {list}",
                "{n} additions kept: you cannot edit their analysis: {list}",
                { list: listOf(locked) },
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

/**
 * The recap lines under the write summary, from `summary.planned`:
 * `sameFormat` (files added next to one of the same format, `null` when none)
 * and `displays` (the non-zero parts of `planned.displays`, joined; may be empty).
 */
export const recapLines = (planned) => {
    const same = (planned && planned.same_format) || 0;
    const displays = (planned && planned.displays) || {};
    const parts = [
        [
            displays.auto,
            "mfRecapDisplayAuto",
            "{n} with the display of their technique",
        ],
        [
            displays.chosen,
            "mfRecapDisplayChosen",
            "{n} with a display you chose",
        ],
        [displays.none, "mfRecapDisplayNone", "{n} without a display"],
    ]
        .filter(([n]) => n > 0)
        .map(([n, key, fallback]) => tv(key, fallback, { n }));
    return {
        sameFormat: same
            ? plural(
                  same,
                  "mfRecapSameFormat",
                  "of which {n} file added next to one of the same format",
                  "of which {n} files added next to one of the same format",
              )
            : null,
        displays: parts.join(", "),
    };
};

/**
 * The toast after a decision (`answer` of `POST decisions`): the changed
 * count, then the skipped reasons with their counts. `validate_codes` counts
 * codes, not files.
 */
export const actionToast = (action, answer) => {
    const changed = (answer && answer.changed) || 0;
    const codes = action === "validate_codes";
    let text = codes
        ? plural(changed, "mfToastCodes", "{n} code saved", "{n} codes saved")
        : plural(
              changed,
              "mfToastChanged",
              "{n} file updated",
              "{n} files updated",
          );
    const counts = new Map();
    for (const skip of (answer && answer.skipped) || []) {
        const kept = counts.get(skip.reason);
        if (kept) kept.n += 1;
        else counts.set(skip.reason, { skip, n: 1 });
    }
    if (counts.size) {
        const list = [...counts.values()]
            .map(({ skip, n }) => `${errorText(skip)} (${n})`)
            .join(" ");
        text += `. ${tv("mfToastSkipped", "Left as they were: {list}", { list })}`;
    }
    return text;
};

const defaultLabelOf = (row) =>
    row.cause_label || row.reason_label || row.error_label;

/**
 * The files not written, `[{label, names}]`, grouped by `labelOf(row)` (the
 * server's `cause_label`, else `reason_label`, else `error_label`; a row with
 * none goes to « Other reasons »); the largest group first, ties in order of
 * first appearance.
 */
export const notWrittenGroups = (rows, labelOf = defaultLabelOf) => {
    const groups = new Map();
    for (const row of rows) {
        const label = labelOf(row) || t("mfNotWrittenOther", "Other reasons");
        if (!groups.has(label)) groups.set(label, { label, names: [] });
        groups.get(label).names.push(row.name);
    }
    return [...groups.values()].sort((a, b) => b.names.length - a.names.length);
};
