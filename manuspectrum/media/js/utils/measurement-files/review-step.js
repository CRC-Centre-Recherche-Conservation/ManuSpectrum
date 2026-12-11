import { t, tv } from "../i18n";
import { CAUSE_UI, causeButtons } from "./causes";
import { errorText, notInReviewText, plural } from "./messages";
import { chipQuery, tokenView } from "./review-table";
import { familyName } from "./reference";
import {
    resetLeavesChanges,
    resetPlan,
    stepComplete,
    toDecideCount,
} from "./run-state";

/**
 * The history value of the Review step. `journal` and `last_id` come from
 * `last_action` (the log length and the newest decision's id); they are what
 * « Cancel » at the footer compares the decisions with.
 */
export const reviewValue = (runId, last) => ({
    run_id: runId,
    journal: last ? last.journal : 0,
    last_id: last ? last.id : null,
});

/** `{journal, last_id}` of a history value; an empty log when it has none. */
export const savedMark = (value) => ({
    journal: (value && value.journal) || 0,
    last_id: (value && value.last_id) ?? null,
});

/** Query of `GET runs/<id>/items`: the chip, the cause chip, the search and the grouping. */
export const itemsQuery = ({
    chip = "all",
    cause = "",
    q = "",
    group = "",
}) => ({
    ...chipQuery(chip),
    cause,
    q,
    group,
});

/** « N / M files ready »; the plural agrees with the total. */
export const readyText = (bar) =>
    plural(
        bar.total,
        "mfReadyCount",
        "{done} / {n} file ready",
        "{done} / {n} files ready",
        { done: bar.ready },
    );

/** « After this batch: X of Y analyses complete (before: Z) ». */
export const afterText = (line) =>
    tv(
        "mfAfterBatch",
        "After this import: {after} of {total} analyses complete (before: {before})",
        line,
    );

/** The line `nextHint` stands for; empty when there is none. */
export const hintText = (hint) => {
    if (!hint) return "";
    if (hint.kind === "done") return t("mfHintDone", "Review complete");
    let text = plural(
        hint.n,
        "mfHintDecide",
        "{n} file still awaits a decision before you can continue",
        "{n} files still await a decision before you can continue",
    );
    if (hint.noAnalysis > 0) {
        text += tv("mfHintNoAnalysis", ", of which {m} without an analysis", {
            m: hint.noAnalysis,
        });
    }
    return text;
};

const ACTION_LABELS = {
    assign: ["mfLastAssign", "Analysis chosen"],
    validate: ["mfLastValidate", "Validated"],
    set_aside: ["mfLastSetAside", "Excluded"],
    restore_proposal: ["mfLastRestore", "Reverted to the proposal"],
    apply_display: ["mfLastDisplay", "Display applied"],
    add_anyway: ["mfLastAddAnyway", "Attached anyway"],
    keep_replicas: ["mfLastReplicas", "Kept as replicates"],
    raw_only: ["mfLastRawOnly", "Raw file only"],
    validate_codes: ["mfLastCodes", "Codes validated"],
    technique: ["mfLastTechnique", "Technique changed"],
};

const DECISION_LIMIT = 5;

const decisionText = (row) => {
    const entry = ACTION_LABELS[row.action];
    const label = entry ? t(entry[0], entry[1]) : row.action;
    if (row.action === "technique") {
        if (!row.technique) return label;
        return tv(
            "mfDecisionTechnique",
            "{label} · {analysis}: {before} → {after}",
            {
                label,
                analysis: row.technique.analysis,
                before: row.technique.before || "—",
                after: row.technique.after,
            },
        );
    }
    const count =
        row.action === "validate_codes"
            ? plural(
                  row.codes,
                  "mfToastCodes",
                  "{n} code saved",
                  "{n} codes saved",
              )
            : plural(row.items, "mfFileCount", "{n} file", "{n} files");
    return `${label} · ${count}`;
};

/**
 * One line of « Decisions made » from a server row: `text` (action · count),
 * the `names` it touched (« and n more » past the ones listed), its `analysis`
 * (« → label », or empty) and the `remove` label of its button.
 */
export const decisionRowView = (row) => {
    const text = decisionText(row);
    const listed = row.names || [];
    const more = Math.max(0, row.items - listed.length);
    const names =
        listed.join(", ") +
        (listed.length && more
            ? ` ${plural(more, "mfNamesMore", "and {n} other", "and {n} others")}`
            : "");
    return {
        id: row.id,
        text,
        names,
        title: listed.join(", "),
        analysis: row.analysis
            ? tv("mfDecisionAnalysis", "→ analysis {label}", {
                  label: row.analysis,
              })
            : "",
        remove: tv("mfRemoveLabel", "Remove this decision: {text}", { text }),
        removable: row.removable !== false,
    };
};

/** The lines shown (`DECISION_LIMIT` unless `showAll`) and how many the limit hides. */
export const decisionLines = (rows, showAll) => {
    const shown = showAll ? rows : rows.slice(0, DECISION_LIMIT);
    return { shown, hiddenCount: rows.length - shown.length };
};

/** The question before removing every decision. */
export const removeAllAsk = (count) =>
    tv(
        "mfRemoveAllAsk",
        "Remove the {n} decisions? The files go back to what was proposed after reading.",
        { n: count },
    );

/** What the toast says once decisions are removed (`all`, or the one in `view`). */
export const removedToast = ({ view, all, count, dropped, asked }) => {
    const parts = [
        all
            ? tv("mfRemovedMany", "{n} decisions removed", { n: count })
            : tv("mfRemovedOne", "Decision removed: {text}", {
                  text: view.text,
              }),
    ];
    if (dropped > 0) {
        parts.push(
            plural(
                dropped,
                "mfDropped",
                "{n} later decision no longer applied and was removed",
                "{n} later decisions no longer applied and were removed",
            ),
        );
    }
    if (asked > 0) {
        parts.push(
            plural(
                asked,
                "mfAskedAgain",
                "{n} file needs a new decision",
                "{n} files need a new decision",
            ),
        );
    }
    return parts.join(" · ");
};

const TAB_LABELS = {
    settle: ["mfTabSettle", "To resolve ({n})"],
    decisions: ["mfTabDecisions", "Decisions ({n})"],
};
const RAIL_LABELS = {
    settle: ["mfRailSettle", "To resolve: {n}"],
    decisions: ["mfRailDecisions", "Decisions: {n}"],
};

/** The text of a tab of the side panel: « To settle (n) », « Decisions (n) ». */
export const tabLabel = (tab, n) => tv(...TAB_LABELS[tab], { n });

/** The name of a rail button: « To settle: n », « Decisions: n ». */
export const railLabel = (tab, n) => tv(...RAIL_LABELS[tab], { n });

/**
 * What the footer's save does: `{complete: true}`, or a notice while files
 * wait (`notice`, kept in the step; the step is not complete), or an `error`
 * when the batch is not at the review any more.
 */
export const saveOutcome = ({ phase, readyToWrite, review }) => {
    if (stepComplete("review", { phase, readyToWrite, dirty: false })) {
        return { complete: true };
    }
    if (phase === "review" && !readyToWrite) {
        const n = toDecideCount(review);
        return {
            complete: false,
            notice: plural(
                n,
                "mfSavedLeft",
                "Saved. {n} file still awaits a decision before the next step.",
                "Saved. {n} files still await a decision before the next step.",
            ),
        };
    }
    return { complete: false, error: notInReviewText() };
};

/**
 * The footer's « Cancel »: undoes, one after the other, the decisions made
 * since the last save, then reads `last_action` again (`reread`, else the last
 * answer's). `leaves`
 * is true when the log cannot be brought back to the saved one (an undo
 * followed by a new decision). A refusal other than `nothing_to_undo` is thrown.
 */
export const runReset = async ({ api, runId, saved, last, reread }) => {
    const wanted = resetPlan(saved, last);
    let latest = last;
    let undone = 0;
    for (let i = 0; i < wanted; i += 1) {
        try {
            const answer = await api.undoDecision(runId);
            latest = answer.last_action;
            undone += 1;
        } catch (error) {
            if (error && error.reason === "nothing_to_undo") break;
            throw error;
        }
    }
    if (reread) latest = await reread();
    return { last: latest, leaves: resetLeavesChanges(saved, latest), undone };
};

const STEP_FOR = {
    items_pending: () => "review",
    run_not_in_review: (phase) =>
        phase === "collecting" || phase === "preparing" ? "files" : "run",
    written: () => "run",
    writing: () => "run",
    preparing: () => "files",
};
const STEP_NAMES = {
    files: ["mfStepFiles", "Files"],
    review: ["mfStepReview", "Review"],
    run: ["mfStepRun", "Import"],
};

/**
 * The text of a refused request (`error`: an `ApiError`) and, for the batch-state ones,
 * the step to go back to (`step`: `files`, `review`, `run`).
 */
export const conflictHint = (error, phase) => {
    const reason = error && error.reason;
    const text = errorText(error);
    const pick = STEP_FOR[reason];
    if (!pick) return { text, step: null };
    const step = pick(phase);
    const [key, fallback] = STEP_NAMES[step];
    const back = tv("mfGoBackTo", "Go back to the « {step} » step.", {
        step: t(key, fallback),
    });
    return { text: `${text.replace(/\.$/, "")}. ${back}`, step };
};

/** Why the review cannot be changed, empty while it is open or still being prepared. */
export const phaseNote = (phase) =>
    ["writing", "written", "undoing", "undone"].includes(phase)
        ? t(
              "mfReviewClosed",
              "The files have been imported: these decisions can no longer be modified.",
          )
        : "";

const DECISIONS = {
    ready: ["mfDecisionReady", "Ready"],
    pending: ["mfDecisionPending", "Pending decision"],
    aside: ["mfDecisionAside", "Excluded"],
};

/** Title of a group of the table for the grouping in use. */
export const groupTitle = (key, mode) => {
    if (mode === "folio") {
        return key
            ? tv("mfGroupFolio", "Folio {folio}", {
                  folio: String(key).replace(/^f\.?\s*/i, ""),
              })
            : t("mfGroupNoFolio", "No folio");
    }
    if (mode === "technique")
        return key || t("mfGroupNoTechnique", "No technique");
    if (mode === "state") {
        const entry = DECISIONS[key];
        return entry ? t(entry[0], entry[1]) : key;
    }
    return "";
};

const pctOf = (n, total) => `${(total ? (n * 100) / total : 0).toFixed(2)}%`;

/** The counts line of a group (non-zero parts) and the shares of its mini bar. */
export const groupCounts = (group) => {
    const { ready, pending, aside } = group.counts;
    const total = ready + pending + aside;
    const parts = [];
    if (ready) parts.push(tv("mfGroupReady", "{n} ready", { n: ready }));
    if (pending)
        parts.push(tv("mfGroupPending", "{n} pending", { n: pending }));
    if (aside)
        parts.push(
            plural(
                aside,
                "mfGroupAside",
                "{n} file excluded",
                "{n} files excluded",
            ),
        );
    return {
        text: parts.join(" · "),
        widths: {
            ready: pctOf(ready, total),
            pending: pctOf(pending, total),
            aside: pctOf(aside, total),
        },
    };
};

/** A new set of folded keys with `key` flipped. */
export const toggleFold = (folded, key) => {
    const next = new Set(folded);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
};

/** « Fold all / unfold all »: every foldable group folded unless all already are. */
export const foldAll = (groups, folded) => {
    const keys = groups.filter((g) => !g.single).map((g) => g.key);
    const all = keys.length > 0 && keys.every((key) => folded.has(key));
    return all ? new Set() : new Set(keys);
};

/** Each group with `folded` and the rows to render (`visible`, none when folded). */
export const visibleGroups = (groups, folded) =>
    groups.map((group) => {
        const isFolded = !group.single && folded.has(group.key);
        return {
            ...group,
            folded: isFolded,
            visible: isFolded ? [] : group.rows,
        };
    });

/** A new selection with `ids` added (`on`) or removed. */
export const toggleSelection = (selected, ids, on) => {
    const next = new Set(selected);
    for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
    }
    return next;
};

/** The ids of `rows` between two of them, both included, in either order; `to` alone when `from` is not shown. */
export const rangeIds = (rows, from, to) => {
    const ids = rows.map((row) => row.id);
    const a = ids.indexOf(from);
    const b = ids.indexOf(to);
    if (a < 0 || b < 0) return [to];
    return ids.slice(Math.min(a, b), Math.max(a, b) + 1);
};

/** `all`, `some` or `none` of a group's rows are selected. */
export const groupSelection = (group, selected) => {
    const n = group.rows.filter((row) => selected.has(row.id)).length;
    if (n === 0) return "none";
    return n === group.rows.length ? "all" : "some";
};

/** The selection without the ids `rows` no longer holds. */
export const pruneSelection = (selected, rows) => {
    const present = new Set(rows.map((row) => row.id));
    return new Set([...selected].filter((id) => present.has(id)));
};

const STATUS_LABELS = {
    written: ["mfStatusWritten", "Attached"],
    failed: ["mfStatusFailed", "Failed"],
    ready: ["mfStatusReady", "Ready"],
    aside: ["mfStatusAside", "Excluded"],
    none: ["mfStatusNone", "No analysis"],
    decide: ["mfStatusDecide", "Pending decision"],
};

/** Badge text of a `rowView` status. */
export const statusLabel = (status) => {
    const entry = STATUS_LABELS[status];
    return entry ? t(entry[0], entry[1]) : status;
};

/** The lower-case extension of a file name with its dot, `""` when it has none. */
export const extOf = (name) => {
    const base = String(name || "")
        .split("/")
        .pop();
    const dot = base.lastIndexOf(".");
    return dot > 0 && dot < base.length - 1
        ? base.slice(dot).toLowerCase()
        : "";
};

/** « already .ext »: the warning of a file of a format the Analysis already holds. */
export const sameFormatText = (name) => {
    const ext = extOf(name);
    return ext
        ? tv("mfSameFormat", "already {ext}", { ext })
        : t("mfSameFormatAny", "already one of this format");
};

const label = (pair) => (pair[0] ? t(pair[0], pair[1]) : pair[1]);

/** Tooltip of a name piece: what it means and where the reading came from. */
export const tokenTitle = (token) => {
    const view = tokenView(token);
    return `${label(view.meaning)} · ${label(view.source)}`;
};

/**
 * One row of the causes block: the cause's type, the server's wording, how
 * many files wait, the « See them » text and the buttons (`causeButtons`).
 */
export const causeRowView = (row) => {
    const ui = CAUSE_UI[row.cause];
    return {
        cause: row.cause,
        type: ui ? label(ui.type) : row.cause,
        title: row.label,
        pending: row.pending,
        settled: row.settled,
        count: plural(
            row.pending,
            "mfCauseToDecide",
            "{n} file pending decision",
            "{n} files pending decision",
        ),
        see: plural(row.pending, "mfCauseSee", "See the file", "See the {n}"),
        buttons: causeButtons(row),
    };
};

/** The filter chips of the picker for a row: its technique and its folio. */
export const pickerChips = (row) => {
    if (!row) return [];
    const chips = [];
    if (row.technique && row.technique.preset) {
        chips.push({
            key: "technique",
            value: row.technique.preset,
            text: tv("mfChipTechnique", "Same technique · {label}", {
                label: row.technique.label,
            }),
        });
    }
    if (row.group_folio) {
        chips.push({
            key: "folio",
            value: row.group_folio,
            text: tv("mfChipFolio", "Same folio · f. {folio}", {
                folio: String(row.group_folio).replace(/^f\.?\s*/i, ""),
            }),
        });
    }
    return chips;
};

/** Query of `GET runs/<id>/analyses` for the picker: the chips that are on, the search, the item. */
export const pickerParams = ({ row, chips, q }) => ({
    q,
    technique:
        chips.technique && row && row.technique ? row.technique.preset : "",
    folio: chips.folio && row && row.group_folio ? row.group_folio : "",
    item: row ? row.id : "",
});

/** Tags on an analysis of the picker: `{kind, text}`. */
export const analysisTags = (analysis, fileName) => {
    const tags = [];
    if (analysis.proposed) {
        tags.push({ kind: "prop", text: t("mfTagProposed", "proposed") });
    }
    if (analysis.already > 0) {
        tags.push({
            kind: "plain",
            text: plural(
                analysis.already,
                "mfTagAlready",
                "already: {n} file",
                "already: {n} files",
            ),
        });
    }
    if (analysis.receives > 0) {
        tags.push({
            kind: "incoming",
            text: plural(
                analysis.receives,
                "mfTagReceives",
                "already receives {n} file of this import",
                "already receives {n} files of this import",
            ),
        });
    }
    if (analysis.same_format) {
        tags.push({ kind: "warn", text: sameFormatText(fileName) });
    }
    return tags;
};

/** Label of a family the dictionary offers: the server's word, else the key it sent. */
export const familyLabel = (family) => {
    const name = familyName(family);
    if (name) return name;
    return family === "ignore"
        ? t("mfFamilyIgnore", "Ignore this code")
        : family;
};

/**
 * The dictionary dialog from `GET codes`: the user's rows (code, family,
 * day added), the common ones, the families offered and the total count.
 */
export const codesView = (answer) => {
    const user = (answer.codes || []).map((row) => ({
        code: row.code,
        family: row.family,
        familyLabel: familyLabel(row.family),
        added: row.created_at ? row.created_at.slice(0, 10) : "",
    }));
    const common = (answer.common || []).map((row) => ({
        code: row.code,
        familyLabel: familyLabel(row.family),
    }));
    return {
        user,
        common,
        count: user.length + common.length,
        families: (answer.families || []).map((value) => ({
            value,
            label: familyLabel(value),
        })),
    };
};

/** `{code: family}` of the codes a family was chosen for: the params of `validate_codes`. */
export const codeChoices = (choices) =>
    Object.fromEntries(Object.entries(choices).filter(([, family]) => family));

const CHIP_LABELS = {
    all: ["mfChipAll", "All"],
    decide: ["mfChipDecide", "Pending decision"],
    none: ["mfChipNone", "No analysis"],
    ready: ["mfChipReady", "Ready"],
    aside: ["mfChipAside", "Excluded"],
};

/** Text of a status chip above the table. */
export const chipLabel = (chip) => {
    const entry = CHIP_LABELS[chip];
    return entry ? t(entry[0], entry[1]) : chip;
};

/** The short name of a cause, as the list, the « Reason » menu and the table show it. */
export const causeName = (cause) => {
    const ui = CAUSE_UI[cause];
    return ui ? label(ui.type) : cause;
};

/** The choices of the « Reason » menu: all, then every cause of the batch with its count. */
export const causeOptions = (causes) => [
    { cause: "", text: t("mfReasonAll", "All") },
    ...causes.map((row) => ({
        cause: row.cause,
        text: `${causeName(row.cause)} (${row.pending + row.settled})`,
    })),
];

/** The short reason under the state of a row that will not be written as it is; empty when the state already says it. */
export const rowReason = (row, status) => {
    if (!row.cause || !["aside", "decide", "none"].includes(status)) return "";
    const name = causeName(row.cause);
    return name === statusLabel(status) ? "" : name;
};

/**
 * Where Tab sends the focus inside a dialog of `length` focusable elements
 * when `index` has it (`-1`: outside them): the index to focus, or `null` to
 * let the browser move on.
 */
export const tabTarget = (length, index, shift) => {
    if (!length) return null;
    if (index < 0) return shift ? length - 1 : 0;
    if (!shift && index === length - 1) return 0;
    if (shift && index === 0) return length - 1;
    return null;
};

/** The text of the « set everything aside » button: every file still to decide. */
export const setAsideAllLabel = (review) =>
    tv("mfSetAsideAll", "Exclude all ({n})", {
        n: toDecideCount(review),
    });

/** The rows an action may touch: those whose `view` is not locked. */
export const unlockedRows = (rows, view) =>
    rows.filter((row) => !view(row).locked);

/** The label of the analysis of a row, its id when it has no label, empty without one. */
export const analysisLabel = (row) =>
    row.analysis ? row.analysis.label || row.analysis.id : "";

/** The title of an analysis group: its label (its id without one), « No analysis » without an analysis. */
export const analysisTitle = (analysis) =>
    analysis ? analysis.label || analysis.id : t("mfNoAnalysis", "No analysis");
