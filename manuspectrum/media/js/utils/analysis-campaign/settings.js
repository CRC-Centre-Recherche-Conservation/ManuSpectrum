import { t, tv } from "../i18n";
import { familyLabel } from "../measurement-files/review-step";
import { IGNORE_CHOICE } from "./tables";
import { fieldLabel, sourceLabel } from "./labels";
import { chosenSource, genreChoices } from "./to-decide";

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

/** A row key of the server (`file:<folder>/<stem>`, `<family>:<n>@<folio>`) as a person reads it. */
const rowKeyText = (key) => {
    if (key.startsWith("file:")) return key.slice("file:".length);
    const spot = /^([a-z_]+):(\d+)@(.+)$/.exec(key);
    return spot ? `${familyLabel(spot[1])} ${spot[2]}, ${spot[3]}` : key;
};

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
 * the request that removes the answer (`{kind, key, forget}`). A priority
 * answer says the source chosen, not the whole order.
 */
export const answerRows = (answers, labels = {}) =>
    settingsView(answers, labels).groups.flatMap((group) =>
        group.rows.map((row) => {
            const chosen =
                row.kind === "priority"
                    ? chosenSource(answers.priority[row.key])
                    : undefined;
            return {
                id: row.id,
                text: `${row.name} → ${chosen ? sourceLabel(chosen, { article: true }) : row.value}`,
                body: {
                    kind: ANSWER_NOTICE[row.kind],
                    key: row.key,
                    forget: true,
                },
            };
        }),
    );

const forgetBody = (kind, key) => ({ kind, key, forget: true });

/**
 * The answers the campaign keeps in its own options, outside
 * `options.answers`, as lines to read and remove (`[{id, text, body}]`): the
 * technique mappings, the choice for a name found in several folders, the
 * answers to the same-measurement questions, the confirmed naming rule and the terms left out. *labels* is
 * `{family: {item id: label}}`.
 */
export const optionAnswers = (options, labels = {}) => {
    const held = options || {};
    const lines = settingsView({ technique: held.techniques }, labels)
        .groups.flatMap((group) => group.rows)
        .map((row) => ({
            id: `technique:${row.key}`,
            text: `${row.name} → ${row.value}`,
            body: forgetBody("technique", row.key),
        }));
    const sameName = {
        join: t("acJoinFiles", "Single measurement"),
        separate: t("acSeparateFiles", "One measurement per folder"),
    }[held.same_name];
    if (sameName) {
        lines.push({
            id: "same_name:files",
            text: `${t("acAnswerSameName", "Name found in several folders")} → ${sameName}`,
            body: forgetBody("same_name", "files"),
        });
    }
    for (const [key, entry] of Object.entries(held.pairs || {})) {
        const answer = {
            join: t("acSameMeasurement", "Same measurement"),
            separate: t("acDifferentMeasurements", "Different measurements"),
        }[entry && entry.action];
        if (!answer) continue;
        lines.push({
            id: `ambiguous_pair:${key}`,
            text: `${key.split(" | ").map(rowKeyText).join(", ")} → ${answer}`,
            body: forgetBody("ambiguous_pair", key),
        });
    }
    if (held.naming_rule_confirmed) {
        lines.push({
            id: "naming_rule:files",
            text: `${t("acAnswerNamingRule", "File naming convention")} → ${t("acAnswerConfirmed", "confirmed")}`,
            body: forgetBody("naming_rule", "files"),
        });
    }
    for (const word of held.excluded_words || []) {
        lines.push({
            id: `unknown_word:${word}`,
            text: `${word} → ${t("acLeftOut", "excluded")}`,
            body: forgetBody("unknown_word", word),
        });
    }
    return lines;
};
