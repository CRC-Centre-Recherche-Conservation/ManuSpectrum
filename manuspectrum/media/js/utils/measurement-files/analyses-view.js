import { t } from "../i18n";
import { foldText } from "./displays";

export const ANALYSIS_FILTERS = ["all", "receives", "several", "still_empty"];

/** Analyses of `GET runs/<id>/analyses` kept by a filter: those the batch feeds, feeds twice or more, or leaves without a file. */
export const filterAnalyses = (analyses, filter) => {
    if (filter === "receives")
        return analyses.filter((a) => a.incoming.length >= 1);
    if (filter === "several")
        return analyses.filter((a) => a.incoming.length >= 2);
    if (filter === "still_empty") {
        return analyses.filter((a) => a.after === "without_file");
    }
    return analyses;
};

/** « After this batch: X complete of Y (before: Z) » from the `totals` of the analyses payload. */
export const afterLine = (totals) => ({
    after: totals.complete_after,
    total: totals.analyses,
    before: totals.complete_before,
});

const FILTER_LABELS = {
    all: ["mfAnalysesAll", "All"],
    receives: ["mfAnalysesReceives", "Receive a file"],
    several: ["mfAnalysesSeveral", "Several files"],
    still_empty: ["mfAnalysesEmpty", "Still without a file"],
};

/** Text of an analyses filter. */
export const filterLabel = (filter) => {
    const entry = FILTER_LABELS[filter];
    return entry ? t(entry[0], entry[1]) : filter;
};

/** How many analyses each filter keeps, by filter key. */
export const filterCounts = (analyses) =>
    Object.fromEntries(
        ANALYSIS_FILTERS.map((filter) => [
            filter,
            filterAnalyses(analyses, filter).length,
        ]),
    );

const AFTER = {
    complete: ["ok", "mfAfterComplete", "complete"],
    raw_without_csv: ["raw", "mfAfterRaw", "raw without CSV"],
    without_file: ["none", "mfAfterNone", "no file"],
    csv_only: ["csv", "mfAfterCsvOnly", "CSV only"],
};

/** `{kind, text}` of the « after the batch » badge: `ok`, `raw`, `csv` or `none`. */
export const afterBadge = (after) => {
    const entry = AFTER[after] || AFTER.without_file;
    return { kind: entry[0], text: t(entry[1], entry[2]) };
};

/**
 * One row of the « By analysis » table from an entry of `GET runs/<id>/analyses`:
 * the name and its sub-line, the files already stored (`base`), those the batch
 * brings (`incoming`, `kind` `ready` or `decide`), the badge, and whether the
 * analysis is `dimmed` (not editable: its row is read-only and says why) and
 * `techniqueEditable` (the technique pencil is offered).
 */
export const analysisRowView = (analysis) => ({
    id: analysis.id,
    name: analysis.name,
    sub: [
        analysis.technique && analysis.technique.label,
        (analysis.folios || []).join(", "),
    ]
        .filter(Boolean)
        .join(" · "),
    base: (analysis.files || []).map((file) => file.name),
    incoming: (analysis.incoming || []).map((file) => ({
        id: file.id,
        name: file.name,
        kind: file.decision === "ready" ? "ready" : "decide",
    })),
    after: afterBadge(analysis.after),
    dimmed: analysis.editable === false,
    techniqueEditable: analysis.technique_editable === true,
    note:
        analysis.editable === false
            ? t("mfAnalysisReadOnly", "You cannot edit this analysis.")
            : "",
});

/** The analyses whose name, technique, folios or incoming files hold every word of `query` (accents and case ignored). */
export const searchAnalyses = (analyses, query) => {
    const words = foldText(query).split(/\s+/).filter(Boolean);
    if (!words.length) return analyses;
    return analyses.filter((analysis) => {
        const hay = foldText(
            [
                analysis.name,
                analysis.technique && analysis.technique.label,
                ...(analysis.folios || []),
                ...(analysis.files || []).map((f) => f.name),
                ...(analysis.incoming || []).map((f) => f.name),
            ].join(" "),
        );
        return words.every((word) => hay.includes(word));
    });
};
