const type = (key, fallback) => [key, fallback];

const SET_ASIDE = ["mfActionSetAside", "Exclude them"];
const RAW_ONLY = ["mfActionRawOnly", "Attach the raw file only"];

const button = (action, label, extra = {}) => ({
    action,
    params: {},
    kind: "apply",
    style: "default",
    label,
    ...extra,
});

const mint = { style: "mint" };
const CHOOSE_ANALYSIS = ["mfActionChooseAnalysis", "Choose an analysis…"];
const pickAnalysis = (label) => button("assign", label, { kind: "analysis" });
const createAnalysis = () =>
    button("assign", ["mfActionCreateAnalysis", "Create an analysis…"], {
        kind: "create",
    });
const pickDisplay = () =>
    button("apply_display", ["mfActionChooseDisplay", "Choose a display…"], {
        kind: "display",
    });

/**
 * What the cause list shows for each cause the server names: the short label
 * and the buttons it offers, in order. `kind` says what a button opens:
 * `apply` posts at once, `analysis` and `display` open their picker, `create`
 * Arches' panel to make an Analysis (shown only when the server offers it),
 * `codes` the code table. The server's `actions` decide which of them are shown
 * (`causeButtons`).
 */
export const CAUSE_UI = {
    already_provided: {
        type: type("mfCauseAlreadyProvided", "Already attached"),
        buttons: [
            button("add_anyway", ["mfActionAddAnyway", "Attach anyway"], mint),
            button("set_aside", SET_ASIDE),
        ],
    },
    same_target: {
        type: type("mfCauseSameTarget", "Same analysis and role"),
        buttons: [
            button(
                "keep_replicas",
                ["mfActionKeepReplicas", "Keep as replicates"],
                mint,
            ),
            button("set_aside", SET_ASIDE),
        ],
    },
    unknown_codes: {
        type: type("mfCauseUnknownCodes", "Unrecognised codes"),
        buttons: [
            button(
                "validate_codes",
                ["mfActionValidateCodes", "Validate the codes"],
                { ...mint, kind: "codes" },
            ),
            button("set_aside", [
                "mfActionSetAsideThese",
                "Exclude these files",
            ]),
        ],
    },
    name_alert: {
        type: type("mfCauseNameAlert", "Control keyword"),
        buttons: [
            button("set_aside", [
                "mfActionIgnoreTrials",
                "Exclude these test measurements",
            ]),
            button(
                "keep_replicas",
                ["mfActionAddReplicas", "Attach them as replicates"],
                mint,
            ),
        ],
    },
    near_name: {
        type: type("mfCauseNearName", "Similar name"),
        buttons: [
            button(
                "validate",
                ["mfActionValidateProposal", "Confirm the match"],
                mint,
            ),
            pickAnalysis([
                "mfActionAnotherAnalysis",
                "Choose another analysis…",
            ]),
        ],
    },
    to_confirm: {
        type: type("mfCauseToConfirm", "To confirm"),
        buttons: [
            button("validate", ["mfActionValidate", "Validate"], mint),
            pickAnalysis([
                "mfActionAnotherAnalysis",
                "Choose another analysis…",
            ]),
            button("set_aside", SET_ASIDE),
        ],
    },
    format_vs_technique: {
        type: type(
            "mfCauseFormatVsTechnique",
            "Format incompatible with technique",
        ),
        buttons: [
            pickAnalysis(["mfActionChangeAnalysis", "Change the analysis…"]),
            pickDisplay(),
            button("raw_only", RAW_ONLY, mint),
        ],
    },
    no_display: {
        type: type("mfCauseNoDisplay", "No display configuration"),
        buttons: [
            pickDisplay(),
            button(
                "apply_display",
                ["mfActionNoDisplay", "Attach without a display configuration"],
                { ...mint, params: { none: true } },
            ),
        ],
    },
    content_vs_display: {
        type: type(
            "mfCauseContentVsDisplay",
            "Content incompatible with display",
        ),
        buttons: [
            pickDisplay(),
            button("validate", ["mfActionKeep", "Keep"], mint),
        ],
    },
    other_shelfmark: {
        type: type("mfCauseOtherShelfmark", "Other shelfmark"),
        buttons: [
            pickAnalysis(CHOOSE_ANALYSIS),
            button("set_aside", SET_ASIDE),
        ],
    },
    no_analysis: {
        type: type("mfCauseNoAnalysis", "No analysis"),
        buttons: [
            pickAnalysis(CHOOSE_ANALYSIS),
            createAnalysis(),
            button("set_aside", SET_ASIDE),
        ],
    },
    unreadable_raw: {
        type: type("mfCauseUnreadable", "Unreadable"),
        buttons: [
            button("raw_only", RAW_ONLY, mint),
            button("set_aside", SET_ASIDE),
        ],
    },
    too_large: {
        type: type("mfCauseTooLarge", "Too large"),
        buttons: [
            button("raw_only", RAW_ONLY, mint),
            button("set_aside", SET_ASIDE),
        ],
    },
    in_database: {
        type: type("mfCauseInDatabase", "Already recorded"),
        buttons: [],
    },
    not_measure: {
        type: type("mfCauseNotMeasure", "Not a measurement"),
        buttons: [],
    },
    lab_csv_set_aside: {
        type: type("mfCauseLabCsv", "Laboratory CSV"),
        buttons: [],
    },
    csv_contract: {
        type: type("mfCauseCsvContract", "Non-compliant CSV"),
        buttons: [],
    },
};

const ASSIGN_AT_ANY_COUNT = new Set(["format_vs_technique", "no_analysis"]);

/**
 * The buttons of one row of `GET runs/<id>/causes` (`{cause, actions,
 * pending}`): those of `CAUSE_UI` whose action the server lists. A cause-wide
 * `assign` stays for one pending file, or for the two causes where choosing
 * for all is the usual move; otherwise the analysis is chosen file by file.
 * « Choose another analysis… » needs a proposal to differ from.
 */
export const causeButtons = (causeRow) => {
    const ui = CAUSE_UI[causeRow.cause];
    if (!ui) return [];
    const allowed = new Set(causeRow.actions || []);
    return ui.buttons
        .filter((b) => allowed.has(b.action))
        .filter(
            (b) =>
                b.action !== "assign" ||
                causeRow.pending === 1 ||
                ASSIGN_AT_ANY_COUNT.has(causeRow.cause),
        )
        .map((b) => ({ ...b, params: { ...b.params } }))
        .map((b) =>
            b.action === "assign" &&
            (causeRow.cause === "near_name" ||
                causeRow.cause === "to_confirm") &&
            !allowed.has("validate")
                ? { ...b, label: CHOOSE_ANALYSIS }
                : b,
        );
};

/**
 * The causes still to decide (`pending > 0`): `shown`, the first `limit`
 * unless `showAll`, and `hiddenCount`, how many the limit hides.
 */
export const causeList = (causes, { showAll = false, limit = 5 } = {}) => {
    const open = causes.filter((c) => c.pending > 0);
    const shown = showAll ? open : open.slice(0, limit);
    return {
        shown,
        hiddenCount: open.length - shown.length,
    };
};

/**
 * The codes the review rows could not read, `[{code, count}]` in order of
 * first appearance: tokens of meaning `unknown_code`, merged ignoring case
 * (the spelling seen first is kept), `count` counting tokens.
 */
export const unknownCodes = (rows) => {
    const found = new Map();
    for (const row of rows) {
        for (const token of row.tokens || []) {
            if (token.meaning !== "unknown_code") continue;
            const key = token.piece.toLowerCase();
            const entry = found.get(key);
            if (entry) entry.count += 1;
            else found.set(key, { code: token.piece, count: 1 });
        }
    }
    return [...found.values()];
};

/** Rows grouped by analysis in order of first appearance; rows without one come last (`analysis: null`). */
export const byAnalysis = (rows) => {
    const groups = new Map();
    const none = [];
    for (const row of rows) {
        if (!row.analysis) {
            none.push(row);
            continue;
        }
        if (!groups.has(row.analysis.id)) {
            groups.set(row.analysis.id, { analysis: row.analysis, rows: [] });
        }
        groups.get(row.analysis.id).rows.push(row);
    }
    const out = [...groups.values()];
    if (none.length) out.push({ analysis: null, rows: none });
    return out;
};

/**
 * Body of `POST runs/<id>/decisions`. `validate_codes` acts on the run's
 * codes, not on items: it sends no `item_ids` and the code map as `params`.
 */
export const actionBody = (btn, itemIds, codeMap) =>
    btn.action === "validate_codes"
        ? { action: btn.action, item_ids: [], params: codeMap || {} }
        : { action: btn.action, item_ids: itemIds, params: btn.params || {} };
