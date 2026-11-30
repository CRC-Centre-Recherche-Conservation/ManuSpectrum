import arches from "arches";

import { t, tv, isSingular } from "../i18n";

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

/**
 * Every code the workflow can show for a refused upload, a skipped item or a
 * failed request: server codes, then the client's own (`network`, `forbidden`,
 * `gone`, `bad_response`). Keys are the server's literals;
 * `tests/test_measurement_reason_codes.py` reads this block and checks the
 * server's literals against it.
 */
export const REASON_CODES = {
    not_measure: ["mfReasonNotMeasure", "Not a measurement file."],
    too_large: ["mfReasonTooLarge", "The file is too large."],
    run_full: ["mfReasonRunFull", "The batch is full."],
    duplicate: ["mfReasonDuplicate", "Already in this batch."],
    zip_alone: ["mfReasonZipAlone", "A ZIP archive must be sent on its own."],
    not_in_document: [
        "mfReasonNotInDocument",
        "Not attached to this document.",
    ],
    not_editable: ["mfReasonNotEditable", "You cannot edit this analysis."],
    missing: ["mfReasonMissing", "The file is missing on the server."],
    type_not_allowed: [
        "mfReasonTypeNotAllowed",
        "This file type is not accepted.",
    ],
    encrypted: ["mfReasonEncrypted", "The archive entry is encrypted."],
    unreadable: ["mfReasonUnreadable", "The file cannot be read."],
    not_prepared: ["mfReasonNotPrepared", "Not prepared yet."],
    settled: ["mfReasonSettled", "Nothing left to decide for it."],
    unchanged: ["mfReasonUnchanged", "Already as asked."],
    paired: ["mfReasonPaired", "Follows its partner file."],
    no_csv: ["mfReasonNoCsv", "No CSV to write."],
    raw_only_kept: ["mfReasonRawOnlyKept", "Already kept as a raw file only."],
    fixed_analysis: [
        "mfReasonFixedAnalysis",
        "Its analysis cannot be changed.",
    ],
    no_analysis: ["mfReasonNoAnalysis", "No analysis chosen."],
    bad_request: ["mfReasonBadRequest", "The request is not valid."],
    bad_action: ["mfReasonBadAction", "Unknown action."],
    unknown_item: ["mfReasonUnknownItem", "Unknown file."],
    not_validatable: ["mfReasonNotValidatable", "Nothing to validate."],
    not_already_provided: [
        "mfReasonNotAlreadyProvided",
        "Not an already provided file.",
    ],
    not_replicas: ["mfReasonNotReplicas", "Not a set of replicas."],
    run_document_mismatch: [
        "mfReasonRunDocumentMismatch",
        "This batch belongs to another document.",
    ],
    no_editable_analysis: [
        "mfReasonNoEditableAnalysis",
        "No analysis of this document can be edited.",
    ],
    document_unavailable: [
        "mfReasonDocumentUnavailable",
        "The document is unavailable.",
    ],
    run_not_collecting: [
        "mfReasonRunNotCollecting",
        "Files can no longer be added to this batch.",
    ],
    no_files: ["mfReasonNoFiles", "No file was sent."],
    items_pending: [
        "mfReasonItemsPending",
        "Some files are still to decide at the Review step",
    ],
    nothing_to_write: ["mfReasonNothingToWrite", "Nothing to write."],
    run_not_in_review: [
        "mfReasonRunNotInReview",
        "The batch is not at the Review step.",
    ],
    run_not_retryable: [
        "mfReasonRunNotRetryable",
        "This batch cannot be retried.",
    ],
    nothing_to_retry: ["mfReasonNothingToRetry", "Nothing to retry."],
    run_not_writing: [
        "mfReasonRunNotWriting",
        "The batch is not being written.",
    ],
    writing: [
        "mfReasonWriting",
        "The batch is being written: wait for the end or stop it first.",
    ],
    preparing: [
        "mfReasonPreparing",
        "The batch is being prepared: wait for the end or stop it first.",
    ],
    nothing_to_undo: ["mfReasonNothingToUndo", "Nothing to undo."],
    written: [
        "mfReasonWritten",
        "The batch is already written: decisions can no longer change.",
    ],
    nothing_changed: ["mfReasonNothingChanged", "Nothing changed."],
    bad_code: ["mfReasonBadCode", "This code is not valid."],
    bad_family: ["mfReasonBadFamily", "This family is not valid."],
    unknown_display: ["mfReasonUnknownDisplay", "Unknown display."],
    unknown_analysis: ["mfReasonUnknownAnalysis", "Unknown analysis."],
    too_many_codes: ["mfReasonTooManyCodes", "Too many codes at once."],
    request_too_large: ["mfReasonRequestTooLarge", "The request is too large."],
    too_many_files: ["mfReasonTooManyFiles", "Too many files in one request."],
    step_left: [
        "mfReasonStepLeft",
        "Leaving this step stopped the upload: the files below were not sent.",
    ],
    paths_mismatch: [
        "mfReasonPathsMismatch",
        "The file paths do not match the files.",
    ],
    zip_size_mismatch: [
        "mfReasonZipSizeMismatch",
        "The ZIP archive does not match its declared size.",
    ],
    zip_too_many_entries: [
        "mfReasonZipTooManyEntries",
        "The ZIP archive holds too many files.",
    ],
    zip_too_large_uncompressed: [
        "mfReasonZipTooLargeUncompressed",
        "The ZIP archive is too large once unpacked.",
    ],
    zip_ratio: ["mfReasonZipRatio", "The ZIP archive expands too much."],
    zip_bad_zip: ["mfReasonZipBadZip", "The ZIP archive cannot be read."],
    bytes_missing: [
        "mfReasonBytesMissing",
        "The staged file is missing on the server.",
    ],
    analysis_missing: [
        "mfReasonAnalysisMissing",
        "The analysis no longer exists.",
    ],
    pair_incomplete: [
        "mfReasonPairIncomplete",
        "The raw file and its CSV are not both ready.",
    ],
    write_failed: ["mfReasonWriteFailed", "The write failed."],
    write_timeout: ["mfReasonWriteTimeout", "The write took too long."],
    network: ["mfReasonNetwork", "The server could not be reached."],
    forbidden: [
        "mfReasonForbidden",
        "Your session has expired: sign in again.",
    ],
    gone: ["mfReasonGone", "This batch no longer exists on the server."],
    bad_response: [
        "mfReasonBadResponse",
        "The server's answer could not be read.",
    ],
};

/** The text of a server code or of an `ApiError` (its `reason`); an unknown code is named in the fallback. */
export const errorText = (errorOrCode) => {
    const code =
        errorOrCode && typeof errorOrCode === "object"
            ? errorOrCode.reason
            : errorOrCode;
    const entry = Object.prototype.hasOwnProperty.call(REASON_CODES, code)
        ? REASON_CODES[code]
        : null;
    return entry
        ? t(entry[0], entry[1])
        : tv("mfErrorUnknown", "The server refused the request ({code}).", {
              code: code ?? "",
          });
};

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
            "Nothing has been written to the analyses yet: only your upload and your choices will be erased.",
        );
    }
    return tv(
        "mfDeleteWritten",
        "This batch added {raw} and {csv}: only those will be removed. The analyses, their earlier files and everything not added here stay as they are. An addition someone has changed since is kept and reported.",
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
    t(
        "mfDeleteGone",
        "This batch no longer exists on the server (erased after 30 days without activity, or deleted from another tab). Only this workflow will be erased.",
    );

/** Shown when the workflow never created a batch (its first step was not saved). */
export const noBatchText = () =>
    t(
        "mfDeleteNoBatch",
        "This workflow has not started a batch yet. Only this workflow will be erased.",
    );

/** Shown when the undo takes longer than the page waits for. */
export const undoSlowText = () =>
    t(
        "mfDeleteSlow",
        "The removal is taking longer than expected. The workflow is kept: delete again later to check it.",
    );

/** Shown while the undo of a written batch runs. */
export const undoingText = () =>
    t("mfDeleteUndoing", "Removing what this batch added…");

/** Shown when the undo ended with additions it could not remove. */
export const undoFailedText = () =>
    t(
        "mfDeleteFailed",
        "Some additions could not be removed. The workflow is kept: delete again to retry.",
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
                "{n} addition changed since and kept: {list}",
                "{n} additions changed since and kept: {list}",
                { list: listOf(modified) },
            ),
        );
    }
    if (locked.length > 0) {
        lines.push(
            plural(
                locked.length,
                "mfUndoNotEditable",
                "{n} addition kept, you cannot edit its analysis: {list}",
                "{n} additions kept, you cannot edit their analysis: {list}",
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
        counts.set(skip.reason, (counts.get(skip.reason) || 0) + 1);
    }
    if (counts.size) {
        const list = [...counts]
            .map(([reason, n]) => `${errorText(reason)} (${n})`)
            .join(" ");
        text += `. ${tv("mfToastSkipped", "Left as they were: {list}", { list })}`;
    }
    return text;
};

/**
 * The files not written, `[{label, names}]`, grouped by the server's
 * `cause_label`, else `reason_label`, else `error_label`; the largest group
 * first, ties in order of first appearance.
 */
export const notWrittenGroups = (rows) => {
    const groups = new Map();
    for (const row of rows) {
        const label =
            row.cause_label ||
            row.reason_label ||
            row.error_label ||
            t("mfNotWrittenOther", "Other reasons");
        if (!groups.has(label)) groups.set(label, { label, names: [] });
        groups.get(label).names.push(row.name);
    }
    return [...groups.values()].sort((a, b) => b.names.length - a.names.length);
};
