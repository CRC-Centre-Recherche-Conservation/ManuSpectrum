import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { familyLabel } from "../measurement-files/review-step";
import { decisionKeyMax, textIn } from "../measurement-files/reference";
import { booleanLabel, fieldLabel, sourceLabel } from "./labels";

/** The fields a table column can be placed on, in the order the select shows them. */
export const FIELD_CHOICES = [
    "code",
    "technique",
    "folio",
    "date",
    "word",
    "sample",
    "point",
    "note",
    "instrument",
    "file",
];

const NAMES_SHOWN = 5;

/** The sources that come first whatever the person chose: what is already stored and what was typed. */
const FIXED_SOURCES = ["existing", "typed"];

/** The source a priority answer puts after the fixed ones, `undefined` when it holds none. */
export const chosenSource = (value) =>
    Array.isArray(value)
        ? value.find((source) => !FIXED_SOURCES.includes(source))
        : undefined;

/** A cell value as a short text: a day span, a yes or no, a list, else the value as written. */
export const formatValue = (value) => {
    if (value === null || value === undefined) return "";
    if (typeof value === "boolean") return booleanLabel(value);
    if (Array.isArray(value)) return value.map(formatValue).join(", ");
    if (typeof value === "object") {
        if ("start" in value && "end" in value) {
            return `${value.start} → ${value.end}`;
        }
        return JSON.stringify(value);
    }
    return String(value);
};

const namesLine = (names, total = names.length) => {
    const shown = names.slice(0, NAMES_SHOWN).join(", ");
    const rest = total - Math.min(names.length, NAMES_SHOWN);
    return rest > 0
        ? `${shown} ${tv("mfAndMore", "and {n} more", { n: rest })}`
        : shown;
};

/** The choices of a genre word: single point or imaging, alone, then with each family. */
export const genreChoices = (families) => {
    const kinds = [
        ["point", t("acGenrePoint", "Point measurement")],
        ["imaging", t("acGenreImaging", "Imaging")],
    ];
    const both = ({ value, label }) =>
        kinds.map(([kind, text]) => ({
            value: `${kind}:${value}`,
            text: tv("acGenreWith", "{kind}, {family}", {
                kind: text,
                family: label,
            }),
        }));
    const alone = kinds.map(([kind, text]) => ({
        value: `${kind}:`,
        text,
    }));
    const withFamily = kinds.flatMap((_kind, at) =>
        families.map((family) => both(family)[at]),
    );
    return [...alone, ...withFamily];
};

const genreValue = (choice) => {
    const [kind, family] = String(choice || "").split(":");
    return kind ? { kind, family: family || null } : null;
};

/** The text a person copies to ask the site's contact to add a word, `""` for a notice that is not a word. */
export const requestText = (item) => {
    if (!item || item.kind !== "unknown_word") return "";
    const genre = item.detail && item.detail.field === "genre";
    return tv(
        genre ? "acRequestGenre" : "acRequestTechnique",
        genre
            ? "Request to add a term: « {word} » appears in our campaign data as an Annotate-On genre and matches no term of the site's reference lists. Could it be added?"
            : "Request to add a term: « {word} » appears in our campaign data as an analytical technique and matches no term of the site's reference lists. Could it be added?",
        { word: item.key },
    );
};

const decide = (item, action, extra) => () => ({
    kind: item.kind,
    key: item.key,
    action,
    ...extra,
});

const button = (id, label, { primary = false, body } = {}) => ({
    id,
    label,
    primary,
    kind: "decide",
    ...(body ? { body } : {}),
});

const chosen = (item, action) => (choice) =>
    choice ? { kind: item.kind, key: item.key, action, value: choice } : null;

const select = (id, label, caption, options, initial = "") => ({
    id,
    label,
    caption,
    options,
    initial,
});

const fieldsControl = () =>
    select(
        "field",
        t("acColumnField", "Field of the column"),
        t("acFieldCaption", "Field…"),
        FIELD_CHOICES.map((value) => ({ value, text: fieldLabel(value) })),
    );

const wordView = (item, families) => {
    const genre = item.detail && item.detail.field === "genre";
    const rows = (item.rows || []).length;
    const lines = [
        genre
            ? tv(
                  "acWordGenre",
                  "« {word} »: genre used in the Annotate-On export",
                  {
                      word: item.key,
                  },
              )
            : plural(
                  rows,
                  "acWordRows",
                  "« {word} » · {n} measurement",
                  "« {word} » · {n} measurements",
                  { word: item.key },
              ),
    ];
    const control = genre
        ? select(
              "kind",
              t("acKindOfMeasurement", "Measurement type"),
              t("acKindCaption", "Measurement type…"),
              genreChoices(families),
          )
        : select(
              "family",
              t("acFamilyOfWord", "Technique family"),
              t("mfFamilyCaption", "Family…"),
              families.map((family) => ({
                  value: family.value,
                  text: family.label,
              })),
          );
    const associate = genre
        ? (choice) => {
              const value = genreValue(choice);
              return value
                  ? {
                        kind: item.kind,
                        key: item.key,
                        action: "map",
                        value,
                    }
                  : null;
          }
        : chosen(item, "map");
    return {
        lines,
        control,
        request: requestText(item),
        buttons: [
            button("map", t("acAssociate", "Associate"), {
                primary: true,
                body: associate,
            }),
            button("exclude", t("acExcludeRows", "Exclude these rows"), {
                body: decide(item, "exclude"),
            }),
            {
                id: "request",
                label: t("acAskAddition", "Request its addition to the list"),
                primary: false,
                kind: "request",
            },
        ],
    };
};

const conflictView = (item) => {
    const field = fieldLabel(item.key);
    const choices = (item.detail && item.detail.choices) || [];
    return {
        lines: [
            plural(
                (item.rows || []).length,
                "acConflictRows",
                "{n} measurement disagrees on {field}",
                "{n} measurements disagree on {field}",
                { field },
            ),
        ],
        buttons: choices.map((choice, at) =>
            button(
                `keep:${choice.source}`,
                tv("acKeepSource", "Use {source} ({value})", {
                    source: sourceLabel(choice.source, { article: true }),
                    value: formatValue(choice.value),
                }),
                {
                    primary: at === 0,
                    body: decide(item, "keep", { value: choice.source }),
                },
            ),
        ),
    };
};

const pairView = (item) => {
    const detail = item.detail || {};
    const lines = detail.analyses
        ? [
              plural(
                  detail.analyses.length,
                  "acPairAnalyses",
                  "{n} existing analysis has this name",
                  "{n} existing analyses have this name",
              ),
          ]
        : [
              tv("acPairNames", "May belong to the same measurement: {names}", {
                  names: (detail.names || []).join(", "),
              }),
          ];
    return {
        lines,
        buttons: [
            button("join", t("acSameMeasurement", "Same measurement"), {
                primary: true,
                body: decide(item, "join"),
            }),
            button(
                "separate",
                t("acDifferentMeasurements", "Different measurements"),
                { body: decide(item, "separate") },
            ),
        ],
    };
};

const techniqueView = (item, language) => {
    const detail = item.detail || {};
    const options = (detail.candidates || []).map((candidate) => {
        const labels = candidate.labels || {};
        return {
            value: candidate.id,
            text: textIn(labels, language) || candidate.id,
        };
    });
    return {
        lines: [
            tv(
                "acTechniqueFor",
                "Which reference technique corresponds to « {family} »?",
                {
                    family: familyLabel(item.key),
                },
            ),
        ],
        control: select(
            "technique",
            t("acTechniqueOfList", "Reference technique"),
            t("acTechniqueCaption", "Choose a technique…"),
            options,
            detail.remembered || "",
        ),
        buttons: [
            button("choose", t("acChoose", "Choose"), {
                primary: true,
                body: chosen(item, "choose"),
            }),
        ],
    };
};

const KINDS = {
    naming_rule: (item) => ({
        lines: [],
        examples: ((item.detail && item.detail.examples) || []).map(
            (example) => ({
                name: example.name,
                tokens: example.tokens || [],
            }),
        ),
        buttons: [
            button("confirm", t("acConfirmRule", "Confirm"), {
                primary: true,
                body: decide(item, "confirm"),
            }),
            {
                id: "correct",
                label: t("acCorrect", "Correct the rule"),
                primary: false,
                kind: "dictionary",
            },
        ],
    }),
    other_object: (item) => {
        const detail = item.detail || {};
        return {
            lines: [
                plural(
                    detail.count || 0,
                    "acOtherObject",
                    "{n} file appears to concern another object: {names}",
                    "{n} files appear to concern another object: {names}",
                    {
                        names: namesLine(detail.examples || [], detail.count),
                    },
                ),
            ],
            buttons: [
                button("keep", t("acKeepThem", "Keep them"), {
                    primary: true,
                    body: decide(item, "keep"),
                }),
                button("set_aside", t("acSetThemAside", "Exclude them"), {
                    body: decide(item, "set_aside"),
                }),
            ],
        };
    },
    same_name: (item) => {
        const detail = item.detail || {};
        return {
            lines: [
                plural(
                    detail.count || 0,
                    "acSameName",
                    "{n} name appears in several folders",
                    "{n} names appear in several folders",
                ),
                ...(detail.examples || []).map((names) => names.join(", ")),
            ],
            buttons: [
                button("join", t("acJoinFiles", "Single measurement"), {
                    primary: true,
                    body: decide(item, "join"),
                }),
                button(
                    "separate",
                    t("acSeparateFiles", "One measurement per folder"),
                    {
                        body: decide(item, "separate"),
                    },
                ),
            ],
        };
    },
    unknown_column: (item) => {
        const usable = item.key.length <= decisionKeyMax();
        return {
            lines: [
                tv("acColumnOf", "Column « {header} » of table {table}", {
                    header: item.key,
                    table: (item.detail && item.detail.table) || "",
                }),
            ],
            control: usable ? fieldsControl() : null,
            buttons: usable
                ? [
                      button("map", t("acAssociate", "Associate"), {
                          primary: true,
                          body: chosen(item, "map"),
                      }),
                      button("ignore", t("acIgnore", "Ignore"), {
                          body: decide(item, "ignore"),
                      }),
                  ]
                : [],
        };
    },
    table_unplaced: (item) => {
        const detail = item.detail || {};
        return {
            lines: [
                tv(
                    "acTableNeeds",
                    "« {table} » has no column that names a measurement: expected one of {needs}",
                    {
                        table: detail.table || item.key,
                        needs: (detail.needs || []).map(fieldLabel).join(", "),
                    },
                ),
            ],
            buttons: [],
        };
    },
    table_truncated: (item) => {
        const detail = item.detail || {};
        return {
            lines: [
                tv(
                    "acTableTruncated",
                    "« {table} » was read only up to line {lines}",
                    { table: detail.table || item.key, lines: detail.lines },
                ),
            ],
            buttons: [],
        };
    },
};

/**
 * What the screen shows for one notice of `GET to-decide` (`{kind, key,
 * rows, detail, label}`): `{id, kind, key, title, lines, buttons, control,
 * examples?, request?}`. `title` is the server's sentence (`label`).
 * A button is `{id, label, primary, kind}`: `decide` ones carry `body(choice)`,
 * the request body or `null` while the choice the control asks for is empty;
 * `dictionary` opens the dictionary, `request` shows `request`, a text to copy.
 * `control` is a select `{id, label, caption, options: [{value, text}],
 * initial}` or `null`. A kind this table does not know gives its sentence and
 * nothing to press.
 *
 * `context`: `families` (`[{value, label}]`, the families a word can stand
 * for) and `language` (`en` | `fr`).
 */
export const noticeView = (item, context = {}) => {
    const families = context.families || [];
    const language = context.language || "en";
    const base = {
        id: noticeId(item),
        kind: item.kind,
        key: item.key,
        title: item.label || item.kind,
        lines: [],
        buttons: [],
        control: null,
    };
    if (item.kind === "unknown_word") {
        return { ...base, ...wordView(item, families) };
    }
    if (item.kind === "conflict") return { ...base, ...conflictView(item) };
    if (item.kind === "ambiguous_pair") return { ...base, ...pairView(item) };
    if (item.kind === "technique") {
        return { ...base, ...techniqueView(item, language) };
    }
    const build = Object.prototype.hasOwnProperty.call(KINDS, item.kind)
        ? KINDS[item.kind]
        : null;
    return build ? { ...base, ...build(item) } : base;
};

/** A stable identity for a notice across two reads of the list. */
export const noticeId = (item) => `${item.kind}\u0000${item.key}`;

/**
 * The notices this step settles: the component ones belong to the table step,
 * and an answered one (`answered: {value, from}`) waits for nothing.
 */
export const noticesOf = (items) =>
    (items || []).filter((item) => item.kind !== "component" && !item.answered);

/** The notices of the list that carry an answer: `[{id, title, key, from, value}]`. */
export const answeredOf = (items, context = {}) =>
    (items || [])
        .filter((item) => item.kind !== "component" && item.answered)
        .map((item) => ({
            ...noticeView(item, context),
            from: item.answered.from,
            value:
                item.kind === "conflict" && chosenSource(item.answered.value)
                    ? sourceLabel(chosenSource(item.answered.value), {
                          article: true,
                      })
                    : formatValue(item.answered.value),
        }));

/** How many notices wait for an answer in this step. */
export const pendingCount = (items) => noticesOf(items).length;

/** The notices of *before* that *after* no longer holds: what the last decision settled. */
export const settledAfter = (before, after) => {
    const held = new Set((after || []).map(noticeId));
    return (before || []).filter((item) => !held.has(noticeId(item)));
};

/**
 * The notices settled so far in a session: *settled* (a list of notices)
 * without those pending again in *now*, plus what the change from *previous*
 * to *now* settled, each once.
 */
export const mergeSettled = (settled, previous, now) => {
    const pending = new Set((now || []).map(noticeId));
    const kept = (settled || []).filter((item) => !pending.has(noticeId(item)));
    const held = new Set(kept.map(noticeId));
    const added = settledAfter(previous, now).filter(
        (item) => !held.has(noticeId(item)),
    );
    return [...kept, ...added];
};
