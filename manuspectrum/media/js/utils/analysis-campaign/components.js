import { t, tv } from "../i18n";
import { languageCodes, textIn } from "../measurement-files/reference";
import { has } from "./labels";

const firstWord = (word) => {
    const first = Array.isArray(word) ? word[0] : word;
    return typeof first === "string" ? first.trim() : "";
};

const valueOf = (row, field) =>
    row.cells && row.cells[field] ? row.cells[field].value : null;

export { textIn };

const REASONS = {
    zone: [
        "acWhyZone",
        "the Annotate-On point lies within this component's zone",
    ],
    name: ["acWhyName", "component recognised by its name"],
};

const whyOf = (proposals) => {
    const first = proposals && proposals[0];
    const entry =
        first && has(REASONS, first.reason) ? REASONS[first.reason] : null;
    return entry
        ? t(entry[0], entry[1])
        : t("acWhyNone", "no component recognised");
};

/**
 * The words for a decision (`options.components[key]`): the Component's name,
 * « to create: <name> » (in the page language) or « Whole document ».
 */
export const choiceLabel = (entry, targets) => {
    if (!entry || entry.action === "document") {
        return t("acComponentDocument", "Whole document");
    }
    if (entry.action === "existing") {
        const found = ((targets && targets.components) || []).find(
            (component) => component.id === entry.component,
        );
        return (
            (found && found.name) ||
            t("acComponentUnknown", "a component of the document")
        );
    }
    return tv("acComponentCreate", "to create: {name}", {
        name: textIn(entry.name),
    });
};

const isComponent = (notice) => notice && notice.kind === "component";

/**
 * One line per group of the new rows: `{key, folio, word, codes, rows,
 * decided, changeable, choice, label, proposals, why}`. The groups to decide
 * come first, in the server's order (`notices`, the `component` ones of
 * `GET to-decide`), then the decided ones, in the order of their first row. A
 * row belongs to the group its `group` names (the server's key). `decided`
 * is the server's list of the groups that hold a choice and no written row
 * (`decided` of `GET to-decide`): their line is `changeable` and shows that
 * choice; a group decided in `options.components` that a row has written is
 * listed read-only. `codes` are the lab codes of the group's rows, `choice`
 * the decision (`{action, component | name, type, colour}`, `null` while
 * undecided).
 */
export const groupRows = (notices, decided, options, targets, rows) => {
    const members = new Map();
    for (const row of rows || []) {
        const key = row.group;
        if (!key) continue;
        if (!members.has(key)) members.set(key, []);
        members.get(key).push(row);
    }
    const codesOf = (key) =>
        (members.get(key) || [])
            .map((row) => {
                const code = valueOf(row, "code");
                return typeof code === "string" ? code : "";
            })
            .filter(Boolean);
    const lines = [];
    const seen = new Set();
    for (const notice of (notices || []).filter(isComponent)) {
        const detail = notice.detail || {};
        const proposals = detail.proposals || [];
        seen.add(notice.key);
        lines.push({
            key: notice.key,
            folio: detail.folio || null,
            word: detail.word || "",
            codes: codesOf(notice.key),
            rows: (members.get(notice.key) || []).length,
            decided: false,
            changeable: false,
            choice: null,
            label: "",
            proposals,
            why: whyOf(proposals),
        });
    }
    const open = new Map((decided || []).map((entry) => [entry.key, entry]));
    const decisions = (options && options.components) || {};
    const decidedLine = (key, group, choice) => {
        const first = group[0];
        return {
            key,
            folio: valueOf(first, "folio") || null,
            word: firstWord(valueOf(first, "word")),
            codes: codesOf(key),
            rows: group.length,
            decided: true,
            changeable: open.has(key),
            choice,
            label: choiceLabel(choice, targets),
            proposals: [],
            why: t("acWhyChosen", "chosen manually"),
        };
    };
    for (const [key, group] of members) {
        if (seen.has(key)) continue;
        if (open.has(key)) {
            lines.push(decidedLine(key, group, open.get(key).decision));
        } else if (has(decisions, key)) {
            lines.push(decidedLine(key, group, decisions[key]));
        }
    }
    return lines;
};

/**
 * The body of `POST decisions` for a group: `existing` (`component`), `create`
 * (`name` a text per site language, trimmed, `type`, `colour` or `null`) or `document`.
 * Throws for another action.
 */
export const decisionBody = (key, choice) => {
    const base = { kind: "component", key, action: choice.action };
    if (choice.action === "document") return base;
    if (choice.action === "existing") {
        return { ...base, value: choice.component };
    }
    if (choice.action === "create") {
        const name = choice.name || {};
        return {
            ...base,
            value: {
                name: Object.fromEntries(
                    languageCodes().map((code) => [
                        code,
                        String(name[code]).trim(),
                    ]),
                ),
                type: choice.type,
                colour: choice.colour || null,
            },
        };
    }
    throw new Error(`unknown component action ${choice.action}`);
};

const present = (text) => typeof text === "string" && text.trim() !== "";

/** The sentence that says why a creation draft cannot be sent, `null` when it can. */
export const createError = (draft) => {
    const name = (draft && draft.name) || {};
    if (!languageCodes().every((code) => present(name[code]))) {
        const n = languageCodes().length;
        if (n === 1) return t("acCreateNameOne", "The name is required.");
        return n === 2
            ? t("acCreateNames", "Both names are required.")
            : t("acCreateNamesAll", "Every name is required.");
    }
    if (!present(draft.type)) {
        return t("acCreateType", "Choose a type for the new component.");
    }
    return null;
};

/** The name a new Component is offered with: « <word> - <folio> », the word alone without a folio. */
export const defaultName = (line) =>
    line.folio ? `${line.word} - ${line.folio}` : line.word;

/**
 * The options of a group's select: the placeholder, the Components the server
 * proposed, the other Components of the Document, « + Create », the whole
 * Document. Values are `""`, `component:<id>`, `create`, `document`.
 */
export const selectOptions = (line, targets) => {
    const proposed = new Set((line.proposals || []).map((p) => p.component));
    const components = (targets && targets.components) || [];
    const entry = (component) => ({
        value: `component:${component.id}`,
        label: component.name,
    });
    return [
        { value: "", label: t("acPickPlaceholder", "Choose a component…") },
        ...components.filter((c) => proposed.has(c.id)).map(entry),
        ...components.filter((c) => !proposed.has(c.id)).map(entry),
        {
            value: "create",
            label: tv("acCreateOption", "+ Create “{name}”", {
                name: defaultName(line),
            }),
        },
        {
            value: "document",
            label: t("acComponentDocument", "Whole document"),
        },
    ];
};

/** The value of the select for a line's decision. */
export const selectValue = (line) => {
    const choice = line.choice;
    if (!choice) return "";
    if (choice.action === "existing") return `component:${choice.component}`;
    return choice.action === "create" || choice.action === "document"
        ? choice.action
        : "";
};

/** The decision a select value stands for (`create` is a draft the person completes), `null` for the placeholder. */
export const choiceFrom = (value) => {
    if (value === "document") return { action: "document" };
    if (value === "create") return { action: "create" };
    if (typeof value === "string" && value.startsWith("component:")) {
        return {
            action: "existing",
            component: value.slice("component:".length),
        };
    }
    return null;
};
