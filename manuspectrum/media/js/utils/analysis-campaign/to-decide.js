import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { familyLabel } from "../measurement-files/review-step";

/** The longest key a decision may name (the server refuses a longer one). */
export const DECISION_KEY_MAX = 200;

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

const FIELD_LABELS = {
    code: ["acFieldCode", "Lab code"],
    technique: ["acFieldTechnique", "Technique"],
    folio: ["acFieldFolio", "Folio or view"],
    date: ["acFieldDate", "Measured on"],
    word: ["acFieldWord", "Zone word"],
    sample: ["acFieldSample", "Sample taken"],
    point: ["acFieldPoint", "Spot"],
    note: ["acFieldNote", "Note"],
    instrument: ["acFieldInstrument", "Instrument used"],
    file: ["acFieldFile", "File"],
};

const SOURCE_LABELS = {
    existing: ["acSourceExisting", "the stored analysis"],
    typed: ["acSourceTyped", "what you typed"],
    table: ["acSourceTable", "the table"],
    header: ["acSourceHeader", "the file headers"],
    name: ["acSourceName", "the file names"],
    annotations: ["acSourceAnnotations", "the Annotate-On export"],
    images: ["acSourceImages", "the images"],
    campaign: ["acSourceCampaign", "the campaign"],
};

const NAMES_SHOWN = 5;

const lookup = (table, key) => {
    const entry = Object.prototype.hasOwnProperty.call(table, key)
        ? table[key]
        : null;
    return entry ? t(entry[0], entry[1]) : String(key);
};

/** The label of a row field (`date`, `word`…), the field's own name when it has none. */
export const fieldLabel = (field) => lookup(FIELD_LABELS, field);

/** The label of a source of a cell (`table`, `header`…), as it reads in « Keep the table ». */
export const sourceLabel = (source) => lookup(SOURCE_LABELS, source);

/** A cell value as a short text: a day span, a yes or no, a list, else the value as written. */
export const formatValue = (value) => {
    if (value === null || value === undefined) return "";
    if (typeof value === "boolean") {
        return value ? t("acYes", "Yes") : t("acNo", "No");
    }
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
        ["point", t("acGenrePoint", "Single point")],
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
            ? "Please add the word « {word} » to the genre lists of the site: it appears in our campaign data and matches no term of the existing lists."
            : "Please add the word « {word} » to the technique lists of the site: it appears in our campaign data and matches no term of the existing lists.",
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
                  "« {word} »: a genre of your Annotate-On export",
                  {
                      word: item.key,
                  },
              )
            : plural(
                  rows,
                  "acWordRows",
                  "« {word} » · {n} row",
                  "« {word} » · {n} rows",
                  { word: item.key },
              ),
    ];
    const control = genre
        ? select(
              "kind",
              t("acKindOfMeasurement", "Kind of measurement"),
              t("acKindCaption", "Kind of measurement…"),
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
            button("exclude", t("acExcludeRows", "Set these rows aside"), {
                body: decide(item, "exclude"),
            }),
            {
                id: "request",
                label: t("acAskAddition", "Ask for its addition"),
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
                "{n} row disagrees on {field}",
                "{n} rows disagree on {field}",
                { field },
            ),
        ],
        buttons: choices.map((choice, at) =>
            button(
                `keep:${choice.source}`,
                tv("acKeepSource", "Keep {source} ({value})", {
                    source: sourceLabel(choice.source),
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
                  "{n} analysis already stored has this name",
                  "{n} analyses already stored have this name",
              ),
          ]
        : [
              tv("acPairNames", "Could be one measurement: {names}", {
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
            text: labels[language] || labels.en || labels.fr || candidate.id,
        };
    });
    return {
        lines: [
            tv(
                "acTechniqueFor",
                "Which technique of the list is « {family} »?",
                {
                    family: familyLabel(item.key),
                },
            ),
        ],
        control: select(
            "technique",
            t("acTechniqueOfList", "Technique of the list"),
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
            button("confirm", t("acConfirmRule", "That's right"), {
                primary: true,
                body: decide(item, "confirm"),
            }),
            {
                id: "correct",
                label: t("acCorrect", "Correct"),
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
                    "{n} file seems to belong to another object: {names}",
                    "{n} files seem to belong to another object: {names}",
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
                button("set_aside", t("acSetThemAside", "Set them aside"), {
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
                button("join", t("acJoinFiles", "One measurement"), {
                    primary: true,
                    body: decide(item, "join"),
                }),
                button("separate", t("acSeparateFiles", "One per folder"), {
                    body: decide(item, "separate"),
                }),
            ],
        };
    },
    unknown_column: (item) => {
        const usable = item.key.length <= DECISION_KEY_MAX;
        return {
            lines: [
                tv("acColumnOf", "Column « {header} » of {table}", {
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

/** The notices this step settles: the component ones belong to the table step. */
export const noticesOf = (items) =>
    (items || []).filter((item) => item.kind !== "component");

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
