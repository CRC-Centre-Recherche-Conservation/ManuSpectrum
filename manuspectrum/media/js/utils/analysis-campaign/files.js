import { t } from "../i18n";
import { closeupActions, closeupLine } from "./images";
import { has, labelOf } from "./labels";

/** The lists of the files panel: every file, the files of no row, the files set aside. */
export const FILTERS = ["all", "unplaced", "aside"];

const FILTER_LABELS = {
    all: ["mfChipAll", "All"],
    unplaced: ["acFilterUnplaced", "Not linked"],
    aside: ["mfChipAside", "Excluded"],
};

const ACTION_LABELS = {
    display: ["mfActionChooseDisplay", "Choose a display…"],
    raw_only: ["mfActionRawOnly", "Attach the raw file only"],
    aside: ["acActionExclude", "Exclude"],
    restore: ["acActionKeep", "Include again"],
    restore_table: ["acActionRestoreTable", "Include this table again"],
    add: ["mfActionAddAnyway", "Attach anyway"],
    keep: ["acActionKeep", "Include again"],
    attach: ["acActionAttach", "Attach to a measurement"],
    own: ["acActionOwn", "Separate analysis"],
    remove_table: ["acActionRemoveTable", "Remove this table"],
    remove_export: ["acActionRemoveExport", "Remove this export"],
    restore_export: ["acActionRestoreExport", "Include this export again"],
};
const TABLE_NATURES = ["table", "annotations"];

const NATURE_LABELS = {
    measure: ["acNatureMeasure", "Measurement"],
    image: ["acNatureImage", "Image"],
    table: ["acNatureTable", "Table"],
    annotations: ["acNatureAnnotations", "Annotate-On export"],
    document: ["acNatureDocument", "Document"],
};

const RAW_CAUSES = ["unreadable_raw", "too_large", "format_vs_technique"];
const IMAGE_SUFFIX = /\.(jpe?g|png|tiff?|bmp)$/i;
const XLSX_SUFFIX = /\.xlsx$/i;
const TABLE_SUFFIX = /\.(xlsx|xls|ods|csv|tsv|txt)$/i;

/** The wording of the two campaign caps by refusal reason (`wordRunFull`). */
export const CAMPAIGN_RUN_FULL_TEXTS = {
    run_full_bytes: [
        "acRunFullBytes",
        "This campaign has reached its size limit ({size}).",
    ],
    run_full_files: [
        "acRunFullFiles",
        "This campaign has reached its limit of {files} files.",
    ],
};

const sendRank = (name) => {
    if (TABLE_SUFFIX.test(name)) return 0;
    return IMAGE_SUFFIX.test(name) ? 2 : 1;
};

/**
 * The entries (`{file, relativeDir}`) of a drop in the order the campaign sends
 * them, as a new array: tables and text files, then the other files, then
 * images, each group by name then folder. A run that reaches a cap has then
 * taken its tables.
 */
export const sendOrder = (entries) =>
    [...entries].sort(
        (a, b) =>
            sendRank(a.file.name) - sendRank(b.file.name) ||
            a.file.name.localeCompare(b.file.name) ||
            (a.relativeDir || "").localeCompare(b.relativeDir || ""),
    );

/** The label of a files-panel filter. */
export const filterLabel = (filter) => labelOf(FILTER_LABELS, filter);

const DECISIONS = { remove_table: "aside", restore_table: "restore" };

/** The decision `POST decisions` takes for a panel *action*: the table actions are `aside` and `restore`. */
export const decisionOf = (action) => DECISIONS[action] || action;

const EXPORT_WORDS = {
    remove_table: "remove_export",
    restore_table: "restore_export",
};

/**
 * The label of a file action (`display`, `raw_only`, `aside`, `restore`, `add`,
 * `keep`, `attach`, `own`, `remove_table`, `restore_table`); *file* names an
 * Annotate-On export in the words of an export, not of a table.
 */
export const actionLabel = (action, file) =>
    labelOf(
        ACTION_LABELS,
        file && file.nature === "annotations" && EXPORT_WORDS[action]
            ? EXPORT_WORDS[action]
            : action,
    );

/** `{page, unplaced?, aside?}`, the query of `api.listFiles` for a *filter* and a 1-based *page*. */
export const pageQuery = (filter, page) => {
    const query = { page: Math.max(Number(page) || 1, 1) };
    if (filter === "unplaced") query.unplaced = true;
    if (filter === "aside") query.aside = true;
    return query;
};

/**
 * The phase the shared deposit is given: it takes files while the run is
 * `collecting`, and the campaign also takes them in `review`.
 */
export const depositPhase = (phase) =>
    phase === "review" ? "collecting" : phase;

/**
 * `{fileBytes, aloneBytes}` for the shared deposit, from *getLimits*, a
 * function of the limits `GET runs/<id>?with=limits` gave. An image is held
 * to `image_bytes` and may travel alone up to it; a `.xlsx` to `table_bytes`;
 * any other file to the larger of `file_bytes` and `table_bytes`, since only
 * the server tells a CSV table from a measurement. A missing bound falls back
 * to `file_bytes`; the server stays the judge of every file.
 */
export const depositLimits = (getLimits) => {
    const bounds = () => {
        const limits = getLimits() || {};
        const file = limits.file_bytes;
        return {
            file,
            image: limits.image_bytes ?? file,
            table: limits.table_bytes ?? file,
            hasImage: limits.image_bytes !== undefined,
        };
    };
    const nameOf = (entry) => (entry && entry.file && entry.file.name) || "";
    return {
        fileBytes: (entry) => {
            const { file, image, table } = bounds();
            const name = nameOf(entry);
            if (IMAGE_SUFFIX.test(name)) return image;
            if (XLSX_SUFFIX.test(name)) return table;
            return Math.max(file, table);
        },
        aloneBytes: (entry) => {
            const { image, hasImage } = bounds();
            return hasImage && IMAGE_SUFFIX.test(nameOf(entry)) ? image : 0;
        },
    };
};

/** The files deposited since the last reading of the run: `counts.total` less *read*, in `review` only. */
export const newFiles = (run, read) => {
    if (!run || run.state !== "review") return 0;
    const total = (run.counts && run.counts.total) || 0;
    return Math.max(total - (Number(read) || 0), 0);
};

const STATES = {
    converted: ["acStateConverted", "converted"],
    csv: ["acStateCsv", "CSV"],
    raw_only: ["mfDisplayRawOnly", "raw only"],
    unreadable: ["acStateUnreadable", "unreadable"],
    unsupported: ["acStateUnsupported", "not supported"],
    aside: ["mfStatusAside", "Excluded"],
    removed: ["acStateRemoved", "Removed: not read"],
    alert: [
        "acStateAlert",
        "Excluded: its name contains a control keyword (test, blank, reference)",
    ],
    kept: ["acStateKept", "included again"],
    failed: ["mfStatusFailed", "Failed"],
    document: ["acResultDocuments", "not read and not kept"],
};

const TONES = {
    converted: "ready",
    csv: "ready",
    kept: "ready",
    aside: "aside",
    removed: "aside",
    alert: "aside",
    failed: "failed",
};

const stateKey = (file) => {
    if (file.nature === "document" || !file.id) return "document";
    if (file.state === "failed") return "failed";
    if (TABLE_NATURES.includes(file.nature))
        return file.removed ? "removed" : "none";
    if (file.alert && file.kept) return "kept";
    if (file.alert && file.decision !== "aside") return "alert";
    if (file.decision === "aside") return "aside";
    if (file.nature !== "measure") return "none";
    if (file.outcome === "csv") return file.converted ? "converted" : "csv";
    return has(STATES, file.outcome) ? file.outcome : "none";
};

/**
 * One file of `GET files` as a line: `name`, `folder`, `natureText`, the
 * `state` it is in (`{key, text, tone}`, `none` for a file with nothing to say;
 * `tone` is the `mf-b-` badge class suffix: `ready`, `aside`, `failed`, `none`) and
 * the `notes` that go with it: that the analysis already holds it, the cause
 * the server worded, the reason or the failure. Everything is text.
 */
export const fileView = (file) => {
    const key = stateKey(file);
    const wording =
        key === "failed" && file.error_label
            ? file.error_label
            : key === "none"
              ? ""
              : labelOf(STATES, key);
    const notes = [];
    const already = file.cause && file.cause.code === "already_provided";
    if (already) notes.push(t("acStateAlready", "already in the analysis"));
    // The analyses do not exist while the campaign reads its files: "no analysis matches" is never news here.
    const unmatched = file.cause && file.cause.code === "no_analysis";
    for (const text of [
        !unmatched && file.cause && file.cause.label,
        file.reason_label,
        key !== "failed" && file.error_label,
    ]) {
        if (text && !notes.includes(text) && text !== wording) notes.push(text);
    }
    const closeup = closeupLine(file);
    if (closeup) notes.push(closeup);
    return {
        name: file.name,
        folder: file.folder || "",
        nature: file.nature,
        natureText: labelOf(NATURE_LABELS, file.nature),
        state: { key, text: wording, tone: TONES[key] || "none" },
        notes,
    };
};

/**
 * The actions a file of `GET files` allows, in the order the panel shows
 * them, for the flat *run*: none unless the run is in `review`, none for a
 * document set aside (no id) or a file that is neither a measurement nor an
 * isolated image (`attach` or `own`, see `closeupActions`). `keep`:
 * a measurement set aside for an alert word and not put back; `add`: a file
 * the analysis already holds, not yet added; `display`: a CSV; `raw_only`:
 * a converted file or one whose reading failed; `aside` or `restore`;
 * `remove_table` or `restore_table`: a table or an Annotate-On export kept or
 * removed from the run (`removed`; it leaves through the `aside` decision). A file
 * held back for an alert word has `keep` alone: it is no row until put back.
 */
export const fileActions = (file, run) => {
    if (!run || run.state !== "review" || !file.id) return [];
    if (file.nature === "image") return closeupActions(file, run);
    if (TABLE_NATURES.includes(file.nature)) {
        return file.removed ? ["restore_table"] : ["remove_table"];
    }
    if (file.nature !== "measure") return [];
    if (file.alert && !file.kept) return ["keep"];
    const actions = [];
    if (file.cause && file.cause.code === "already_provided" && !file.added) {
        actions.push("add");
    }
    if (file.outcome === "csv") actions.push("display");
    if (
        file.outcome !== "raw_only" &&
        (file.converted || (file.cause && RAW_CAUSES.includes(file.cause.code)))
    ) {
        actions.push("raw_only");
    }
    if (file.decision === "aside") actions.push("restore");
    else actions.push("aside");
    return actions;
};
