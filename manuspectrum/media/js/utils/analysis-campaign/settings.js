import { t, tv } from "../i18n";
import { familyLabel } from "../measurement-files/review-step";
import { IGNORE_CHOICE } from "./tables";
import { fieldLabel, sourceLabel } from "./labels";
import { genreChoices } from "./to-decide";

const KINDS = ["column", "word", "priority", "technique"];
const TITLES = {
    column: ["acSettingsColumns", "Column mappings"],
    word: ["acSettingsWords", "Laboratory terms"],
    priority: ["acSettingsPriority", "Source priority"],
    technique: ["acSettingsTechniques", "Technique mappings"],
};
const GENRE_PREFIX = "genre:";

const textOf = (value) =>
    typeof value === "string" ? value : JSON.stringify(value);

const genreText = (value) => {
    const wanted = `${value.kind}:${value.family || ""}`;
    const families = value.family
        ? [{ value: value.family, label: familyLabel(value.family) }]
        : [];
    const found = genreChoices(families).find((c) => c.value === wanted);
    return found ? found.text : textOf(value);
};

const lineOf = (kind, key, value, labels) => {
    if (kind === "column") {
        return {
            name: key,
            value:
                value === IGNORE_CHOICE
                    ? t("acLeftOut", "excluded")
                    : typeof value === "string"
                      ? fieldLabel(value)
                      : textOf(value),
        };
    }
    if (kind === "word") {
        if (
            key.startsWith(GENRE_PREFIX) &&
            value &&
            typeof value === "object"
        ) {
            return {
                name: tv("acGenreWord", "Annotate-On genre: « {word} »", {
                    word: key.slice(GENRE_PREFIX.length),
                }),
                value: genreText(value),
            };
        }
        return {
            name: key,
            value:
                typeof value === "string" ? familyLabel(value) : textOf(value),
        };
    }
    if (kind === "priority") {
        return {
            name: fieldLabel(key),
            value: Array.isArray(value)
                ? value
                      .map((source) => sourceLabel(source, { article: true }))
                      .join(" › ")
                : textOf(value),
        };
    }
    return {
        name: familyLabel(key),
        value: ((labels || {})[key] || {})[value] || textOf(value),
    };
};

/**
 * The remembered choices of `GET settings` (`{column, word, priority,
 * technique}`, each `{folded key: value}`) as lines to read and forget:
 * `{empty, groups: [{kind, title, rows: [{id, kind, key, name, value}]}]}`.
 * *labels* is `{family: {item id: label}}` for the technique choices; an item
 * without a label shows its id. A kind with nothing remembered has no group.
 */
export const settingsView = (answer, labels = {}) => {
    const known = answer || {};
    const groups = KINDS.map((kind) => {
        const held = known[kind] || {};
        return {
            kind,
            title: t(TITLES[kind][0], TITLES[kind][1]),
            rows: Object.entries(held).map(([key, value]) => ({
                id: `${kind}:${key}`,
                kind,
                key,
                ...lineOf(kind, key, value, labels),
            })),
        };
    }).filter((group) => group.rows.length);
    return { empty: groups.length === 0, groups };
};

/** The families the technique choices are about: each needs its list read to be named. */
export const techniqueFamilies = (answer) =>
    Object.keys((answer && answer.technique) || {});

/** The decision kind each answer kind belongs to: what `POST decisions` names to remove an answer. */
export const ANSWER_NOTICE = {
    column: "unknown_column",
    word: "unknown_word",
    priority: "conflict",
    technique: "technique",
};

/**
 * The answers this campaign holds (`options.answers`, shaped like
 * `GET settings`) as lines to read and remove: `[{id, text, body}]`, `body`
 * the request that removes the answer (`{kind, key, forget}`).
 */
export const answerRows = (answers, labels = {}) =>
    settingsView(answers, labels).groups.flatMap((group) =>
        group.rows.map((row) => ({
            id: row.id,
            text: `${row.name} → ${row.value}`,
            body: { kind: ANSWER_NOTICE[row.kind], key: row.key, forget: true },
        })),
    );
