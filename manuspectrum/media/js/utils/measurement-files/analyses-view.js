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
