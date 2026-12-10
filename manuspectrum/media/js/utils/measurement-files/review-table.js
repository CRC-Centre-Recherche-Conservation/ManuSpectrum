export const CHIPS = ["all", "decide", "none", "ready", "aside"];

/** Query of `GET runs/<id>/items` for a chip; `decide` and `none` both read the pending rows and `chipKeep` splits them. */
export const chipQuery = (chip) =>
    ({
        decide: { decision: "pending" },
        none: { decision: "pending" },
        ready: { decision: "ready" },
        aside: { decision: "aside" },
    })[chip] || {};

export const chipKeep = (chip) => {
    if (chip === "decide") return (row) => row.cause !== "no_analysis";
    if (chip === "none") return (row) => row.cause === "no_analysis";
    return () => true;
};

/** Counts on the chips, from `summary.review`. */
export const chipCounts = (review) => {
    const ready = review.ready || 0;
    const decide = review.to_decide || 0;
    const none = review.no_analysis || 0;
    const aside = review.aside || 0;
    return { all: ready + decide + none + aside, decide, none, ready, aside };
};

/**
 * Consecutive rows with the same `group` (the server sorts by it), each with
 * its counts. `group === ''` gives one group, flagged `single`, so it is never
 * folded.
 */
export const groupRows = (rows, group) => {
    if (!rows.length) return [];
    const tally = (list) => {
        const counts = { ready: 0, pending: 0, aside: 0 };
        for (const row of list) counts[row.decision] += 1;
        return counts;
    };
    const make = (key, list, single) => {
        const counts = tally(list);
        return {
            key,
            rows: list,
            counts,
            allReady: counts.ready === list.length,
            single,
        };
    };
    if (group === "") return [make("", rows, true)];
    const groups = [];
    let current = null;
    for (const row of rows) {
        const key = row.group ?? "";
        if (!current || current.key !== key) {
            current = { key, rows: [] };
            groups.push(current);
        }
        current.rows.push(row);
    }
    return groups.map((g) => make(g.key, g.rows, false));
};

/** Keys of the groups folded when the table opens: every row ready, never a single group. */
export const initialCollapsed = (groups) =>
    new Set(groups.filter((g) => g.allReady && !g.single).map((g) => g.key));

/**
 * What a row shows. `status` is one of `written`, `failed`, `ready`, `aside`,
 * `none` (pending, no analysis) or `decide`; `why` the first of the error, the
 * cause and the reason labels; `locked` when nothing can change it (phase not
 * `review`, or written); `fixedCell` when its analysis cannot be chosen (locked,
 * or not `assignable`); `fixedAnalysis` for a file already stored;
 * `sameFormat` for a file of a format the Analysis already holds.
 */
export const rowView = (row, phase) => {
    let status;
    if (row.state === "written") status = "written";
    else if (row.state === "failed") status = "failed";
    else if (row.decision === "ready") status = "ready";
    else if (row.decision === "aside") status = "aside";
    else status = row.cause === "no_analysis" ? "none" : "decide";
    const locked = phase !== "review" || row.state === "written";
    return {
        status,
        why: row.error_label || row.cause_label || row.reason_label || "",
        locked,
        fixedCell: locked || row.assignable === false,
        fixedAnalysis: row.origin === "stored",
        sameFormat: row.cause === "already_provided",
    };
};

const analysisId = (row) => (row.analysis ? row.analysis.id : null);

/**
 * Which bulk actions apply to the selected rows: a flag is true when one
 * unlocked row can be changed by it.
 */
export const bulkState = (rows, phase = "review") => {
    const open = rows.filter((row) => !rowView(row, phase).locked);
    return {
        count: rows.length,
        assign: open.some((row) => row.origin !== "stored"),
        display: open.some((row) => row.outcome === "csv"),
        validate: open.some(
            (row) => row.decision === "pending" && analysisId(row),
        ),
        setAside: open.some((row) => row.decision !== "aside"),
        restore: open.some(
            (row) =>
                row.decision === "aside" ||
                analysisId(row) !== (row.proposed_analysis_id ?? null),
        ),
    };
};

const MEANINGS = {
    shelfmark: ["mfMeaningShelfmark", "Shelfmark"],
    folio: ["mfMeaningFolio", "Folio reference"],
    colour: ["mfMeaningColour", "Colour"],
    alert: ["mfMeaningAlert", "Control keyword"],
    word: ["mfMeaningWord", "Descriptive term (not used for matching)"],
    code: ["mfMeaningCode", "Technique code"],
    unknown_code: ["mfMeaningUnknownCode", "Unknown code"],
    sequence: ["mfMeaningSequence", "Sequence number"],
    number: ["mfMeaningNumber", "A number"],
    scans: ["mfMeaningScans", "Number of scans"],
};
const SOURCES = {
    name: ["mfSourceName", "name"],
    folder: ["mfSourceFolder", "folder"],
    dictionary: ["mfSourceDictionary", "code dictionary"],
    common: ["mfSourceCommon", "common codes"],
    header: ["mfSourceHeader", "header"],
    content: ["mfSourceContent", "content"],
};

/** Every piece of the path, for the tooltip of the cell. */
export const tokensTitle = (tokens) =>
    (tokens || []).map((token) => token.piece).join(" ") || null;

/** The pieces the table shows: a plain word of a folder, or one the dictionary ignores, says nothing about the file. */
export const tableTokens = (tokens) =>
    (tokens || []).filter(
        (token) => !(token.meaning === "word" && token.source !== "name"),
    );

/** One piece of a file's name as the details list it; `ignored` for a sequence number, which decides nothing. */
export const tokenView = (token) => ({
    piece: token.piece,
    meaning: MEANINGS[token.meaning] || [null, token.meaning],
    source: SOURCES[token.source] || [null, token.source || ""],
    ignored: token.meaning === "sequence",
});
