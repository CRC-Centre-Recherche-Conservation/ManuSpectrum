import { t, tv } from "../i18n";
import {
    techniqueItems,
    techniqueName,
    familyKeys,
} from "../measurement-files/reference";
import { plural } from "../measurement-files/messages";
import { familyLabel } from "../measurement-files/review-step";
import { positionCount, stateOf } from "./image-list";
import { booleanLabel, fieldLabel, has, sourceLabel } from "./labels";

const EDITORS = {
    code: "text",
    word: "text",
    point: "text",
    note: "text",
    technique: "technique",
    folio: "folio",
    date: "date",
    sample: "sample",
    type: "type",
};

const DEGREES = {
    read: ["acDegreeRead", "read"],
    deduced: ["acDegreeDeduced", "deduced"],
    assumed: ["acDegreeAssumed", "assumed"],
    typed: ["acDegreeTyped", "entered"],
};

const COLUMNS = {
    kind: ["acColumnAnalysisType", "Analysis type"],
    files: ["acColumnFiles", "Files"],
    state: ["acColumnState", "Status"],
};

const pair = (table, key) => (has(table, key) ? table[key] : null);
const lookup = (entry) => (entry ? t(entry[0], entry[1]) : null);

/**
 * The label of a column of the table or of a field: the column's own for the
 * ones that show no field (`kind`, `files`, `state`), else the field's
 * (`component` is the column of `word`). `options` are `fieldLabel`'s
 * (`{cell: true}` for the editor and the « why » line of a cell).
 */
export const columnLabel = (key, options) =>
    lookup(pair(COLUMNS, key)) ||
    fieldLabel(key === "component" ? "word" : key, options);

/** `text`, `technique`, `folio`, `date`, `sample`, `type` or `none` (`position`, `instrument`, `file`: not edited in the grid). */
export const editorOf = (field) =>
    has(EDITORS, field) ? EDITORS[field] : "none";

const DECISION_FIELDS = ["technique", "folio", "word", "type"];

/** The analysis types a row may hold, in the order the editor offers them. */
export const ANALYSIS_TYPES = ["point", "chemical_imaging", "macro_micro"];

const TYPE_TEXT = {
    point: ["acGenrePoint", "Point measurement"],
    chemical_imaging: ["acTypeChemicalImaging", "Chemical imaging"],
    macro_micro: ["acTypeMacroMicro", "Macro/micro imaging"],
};

/** The analysis type of a row (`type`; an older answer's `kind` reads as point or chemical imaging). */
export const typeOf = (row) => {
    if (row && has(TYPE_TEXT, row.type)) return row.type;
    return row && row.kind === "imaging" ? "chemical_imaging" : "point";
};

/** The words of an analysis type, the value as written for one this page does not know. */
export const typeText = (type) =>
    has(TYPE_TEXT, type)
        ? t(TYPE_TEXT[type][0], TYPE_TEXT[type][1])
        : String(type || "");

/** The choices of the analysis type editor, `[{value, label}]`. */
export const typeChoices = () =>
    ANALYSIS_TYPES.map((value) => ({ value, label: typeText(value) }));

/**
 * The cell of *field* of *row*, the shape the editors and the bulk fill read.
 * The analysis type is a field of the row itself: its cell carries `row.type`
 * and the degree and claims of the typed value when the server sends them.
 */
export const cellOf = (row, field) => {
    const cell = row.cells && row.cells[field];
    return field === "type" ? { ...(cell || {}), value: typeOf(row) } : cell;
};

/**
 * Whether typing into *field* may change what is left to decide: the server
 * rebuilds the technique and component notices after an edit of the technique,
 * the folio or the word, and after no other.
 */
export const changesDecisions = (field) => DECISION_FIELDS.includes(field);

/** `read`, `deduced`, `assumed`, `typed`, or `empty` for a cell with no value. */
export const degreeOf = (cell) =>
    cell && has(DEGREES, cell.degree) ? cell.degree : "empty";

/** The label of a degree, `""` for an empty cell. */
export const degreeLabel = (degree) => lookup(pair(DEGREES, degree)) || "";

const isObject = (value) =>
    value !== null && typeof value === "object" && !Array.isArray(value);

const dateText = (value) => {
    if (typeof value === "string") return value;
    if (isObject(value) && Array.isArray(value.candidates)) {
        return value.candidates.join(" / ");
    }
    if (isObject(value) && value.start) {
        const end = value.end || value.start;
        return end === value.start ? value.start : `${value.start} – ${end}`;
    }
    return "";
};

const POSITION_TEXT = {
    to_place: () => t("acPositionToPlace", "to place"),
    placed: () => t("acPositionPlaced", "placed"),
    to_check: () => t("acPositionToCheck", "to check"),
    none: () => t("acPositionNone", "no position"),
    stored: () => t("acPositionStored", "recorded"),
};

const sampleText = (value, context) => {
    if (value === true || value === false) return booleanLabel(value);
    if (isObject(value) && value.resource) {
        const names = (context && context.samples) || {};
        return (
            names[value.resource] || t("acSampleExisting", "an existing sample")
        );
    }
    return "";
};

/**
 * What a cell shows: the family label, the folio as stored, a day or a span,
 * « yes » or the name of a stored sample, the placement of the position (« to
 * place », « placed », « to check », « no position » when decided, « stored »),
 * the words joined. A value is text, whatever it holds. `context.samples` maps a
 * stored sample's id to its name; `context.placement` is the row's `placement`
 * (read off the cell when absent); `context.gathered` says a join brought the
 * row's positions together.
 */
export const cellText = (field, cell, context) => {
    const value = cell ? cell.value : null;
    if (field === "position") {
        const state =
            (context && context.placement) ||
            stateOf({ cells: { position: cell } });
        const held =
            context && Number.isInteger(context.positions)
                ? context.positions
                : positionCount({ cells: { position: cell } });
        if (held >= 2 && ["placed", "to_check"].includes(state)) {
            if (context && context.gathered && state === "to_check") {
                return tv(
                    "acPositionsGathered",
                    "{n} positions gathered: check them at « Location »",
                    { n: held },
                );
            }
            return plural(
                held,
                "acPositionMany",
                "{n} position",
                "{n} positions",
            );
        }
        return (POSITION_TEXT[state] || POSITION_TEXT.to_place)();
    }
    if (value === null || value === undefined) return "";
    if (field === "type") return typeText(value);
    if (field === "technique") {
        return typeof value === "string"
            ? techniqueName(value) || familyLabel(value)
            : "";
    }
    if (field === "date") return dateText(value);
    if (field === "sample") return sampleText(value, context);
    if (Array.isArray(value)) return value.join(", ");
    return typeof value === "string" ? value : JSON.stringify(value);
};

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

const realDay = (text) => {
    const found = DAY.exec(text);
    if (!found) return false;
    const [year, month, day] = found.slice(1).map(Number);
    const date = new Date(Date.UTC(year, month - 1, day));
    return (
        date.getUTCFullYear() === year &&
        date.getUTCMonth() === month - 1 &&
        date.getUTCDate() === day
    );
};

/**
 * Why a date editor's input cannot be sent, `null` when it can: each day
 * must be a real `YYYY-MM-DD` day, a native date input left half typed
 * (`startBad`, `endBad`) is refused, and the end may not precede the start.
 */
export const dateProblem = (input) => {
    const start = trimmed(input && input.start);
    const end = trimmed(input && input.end);
    const half = Boolean(input && (input.startBad || input.endBad));
    if (half || [start, end].some((day) => day && !realDay(day))) {
        return t(
            "acDateInvalid",
            "Type the date as YYYY-MM-DD, for example 2026-05-01.",
        );
    }
    if (start && end && end < start) {
        return t("acSpanError", "The end date is before the start date.");
    }
    return null;
};

const trimmed = (input) => (typeof input === "string" ? input.trim() : "");

/**
 * The value `PATCH rows` takes for what an editor holds: a text trimmed; a
 * family; a day, or `{start, end}` when the end differs; `true`, `false` or
 * `{resource}` for a sample (`yes`, `no`, an id); words split on `;`, one text
 * or a list. Nothing typed is `null`, which removes the typed value.
 */
export const valueToSend = (field, input) => {
    const editor = editorOf(field);
    if (editor === "date") {
        const start = trimmed(input && input.start);
        const end = trimmed(input && input.end);
        if (!start && !end) return null;
        if (!start || !end || start === end) return start || end;
        return { start, end };
    }
    const text = trimmed(input);
    if (!text) return null;
    if (editor === "sample") {
        if (text === "yes") return true;
        if (text === "no") return false;
        return { resource: text };
    }
    if (field === "word") {
        const words = text
            .split(";")
            .map((word) => word.trim())
            .filter(Boolean);
        if (!words.length) return null;
        return words.length === 1 ? words[0] : words;
    }
    return text;
};

/** What the editor of *field* starts with: the value the cell shows, in the shape `valueToSend` reads back. */
export const inputOf = (field, cell) => {
    const value = cell ? cell.value : null;
    const editor = editorOf(field);
    if (editor === "date") {
        if (typeof value === "string") return { start: value, end: "" };
        if (isObject(value) && value.start) {
            return { start: value.start, end: value.end || "" };
        }
        return { start: "", end: "" };
    }
    if (value === null || value === undefined) return "";
    if (editor === "sample") {
        if (value === true) return "yes";
        if (value === false) return "no";
        return isObject(value) && value.resource ? value.resource : "";
    }
    if (Array.isArray(value)) return value.join("; ");
    return typeof value === "string" ? value : "";
};

/**
 * The value the person typed into a cell before an edit, to put back on
 * « Cancel »: `{known: true, value}` (`null` when none), or `{known: false}`
 * when only the claims can tell (a stored value outranks a typed one; a word
 * list holds the other sources' words too). The claims, when the cell carries
 * them, answer for any field.
 */
export const typedOf = (cell, field) => {
    if (!cell || cell.degree === null || cell.degree === undefined) {
        return { known: true, value: null };
    }
    if (Array.isArray(cell.claims)) {
        const typed = cell.claims.find((claim) => claim.source === "typed");
        return { known: true, value: typed ? typed.value : null };
    }
    if (field === "word") return { known: false };
    if (cell.degree === "typed") return { known: true, value: cell.value };
    return cell.source === "existing"
        ? { known: false }
        : { known: true, value: null };
};

/** The lab code of a row (`GET rows`), `""` when it has none. */
export const rowCode = (row) =>
    cellText("code", row && row.cells && row.cells.code);

const codeOf = (row) => rowCode(row) || "—";

/** The head of a « why » line: « {field} of {code}: {degree} ». */
export const whyHead = (row, field) =>
    tv("acWhyHead", "{field} of {code}: {degree}", {
        field: columnLabel(field, { cell: true }),
        code: codeOf(row),
        degree:
            degreeLabel(degreeOf(row.cells && row.cells[field])) ||
            t("acDegreeEmpty", "empty"),
    });

const claimDegree = (claim) => {
    if (claim.source === "typed") return "typed";
    if (claim.source === "campaign") return "assumed";
    return claim.rule ? "deduced" : "read";
};

const RULES = {
    day_month_read: [
        "acRuleDayMonthRead",
        "day and month order read from the values",
    ],
    day_month_unknown: ["acRuleDayMonthUnknown", "day and month order unknown"],
    family_of_content: ["acRuleContentFamily", "family of the file content"],
    genre_of_zone: ["acRuleGenreOfZone", "kind of the annotated zone"],
};

/**
 * The words of the rule a claim was made by: a stored rule code in the page's
 * language; a sentence an older server stored as it is; nothing for a code
 * this page does not know.
 */
export const ruleText = (rule) => {
    if (typeof rule !== "string" || !rule) return "";
    if (has(RULES, rule)) return t(RULES[rule][0], RULES[rule][1]);
    return /^[a-z][a-z0-9_]*$/.test(rule) ? "" : rule;
};

const claimLine = (claim) => {
    const degree = degreeLabel(claimDegree(claim));
    const source = sourceLabel(claim.source);
    const place =
        claim.locator && claim.locator !== claim.source
            ? ` (${claim.locator})`
            : "";
    const head = source ? `${degree} · ${source}` : degree;
    return tv("acWhyClaim", "{head}{place}: “{raw}”{rule}", {
        head,
        place,
        raw: claim.raw === undefined || claim.raw === null ? "" : claim.raw,
        rule: ruleText(claim.rule) ? ` — ${ruleText(claim.rule)}` : "",
    });
};

/**
 * The lines of a « why »: one per claim of the cell (`row.cells[field].claims`,
 * the row read with `?claims=1`), the one that decided first, then a line when
 * the sources disagree. An empty cell says so; a cell whose claims were not
 * read gives `null`. Every line is text.
 */
export const whyLines = (row, field) => {
    const cell = row.cells && row.cells[field];
    if (!cell || cell.degree === null || cell.degree === undefined) {
        return [
            {
                text: t("acWhyEmpty", "Nothing is known for this field yet."),
                winner: false,
                conflict: false,
            },
        ];
    }
    if (!Array.isArray(cell.claims)) return null;
    let decided = false;
    const lines = cell.claims.map((claim) => {
        const winner = !decided && claim.source === cell.source;
        decided = decided || winner;
        return { text: claimLine(claim), winner, conflict: false };
    });
    if (cell.conflict) {
        lines.push({
            text: t(
                "acWhyConflict",
                "The sources give conflicting values: no value is applied until you decide.",
            ),
            winner: false,
            conflict: true,
        });
    }
    return lines;
};

/**
 * The sample column is a checkbox: the input it works on is `no` (unchecked),
 * `yes` (a new sample) or a stored sample's id, the shapes `valueToSend` reads.
 * `sampleInputOf` is that input for a cell (an empty cell is unchecked).
 */
export const sampleInputOf = (cell) => inputOf("sample", cell) || "no";

/** Whether the checkbox of *input* is checked. */
export const sampleOn = (input) => input !== "no" && input !== "";

/** The input of the checkbox *on* with the choice *choice* (`yes` or a stored id): `no` when unchecked. */
export const sampleInput = (on, choice) =>
    on ? (choice && choice !== "no" ? choice : "yes") : "no";

/** The choice a checked *input* stands for in the select: a stored id, else `yes` (a new sample). */
export const sampleChoice = (input) => (sampleOn(input) ? input : "yes");

/** The select next to a checked sample box: a new sample, then each stored one (`samples` of `GET targets`); none without a stored sample. */
export const sampleOptions = (samples) =>
    samples && samples.length
        ? [
              { value: "yes", label: t("acSampleNew", "new sample") },
              ...samples.map((sample) => ({
                  value: sample.id,
                  label: sample.name,
              })),
          ]
        : [];

/**
 * The choices of a technique editor: an empty one, then every item of the
 * technique list in the server's order. The value a cell holds that the list
 * does not offer (a family) stays offered under its own word; the families
 * stand in for the items when the list could not be read.
 */
export const techniqueChoices = (current = "") => {
    const items = techniqueItems().map((item) => ({
        value: item.id,
        label: item.label,
    }));
    const families = items.length
        ? []
        : familyKeys().map((family) => ({
              value: family,
              label: familyLabel(family),
          }));
    const offered = [...items, ...families];
    const held =
        current && !offered.some((choice) => choice.value === current)
            ? [{ value: current, label: familyLabel(current) }]
            : [];
    return [{ value: "", label: "" }, ...held, ...offered];
};

/**
 * What cancelling a bulk edit of *field* puts back: `{undoable, groups}`, the
 * rows of *views* grouped by the typed value they held (`[{ids, value}]`).
 * Not undoable as soon as one row's typed value cannot be told from its claims
 * (`typedOf`): that row is left out of the groups.
 */
export const undoGroups = (views, field) => {
    const groups = new Map();
    let undoable = true;
    for (const view of views) {
        const before = typedOf(view.row.cells[field], field);
        if (!before.known) {
            undoable = false;
            continue;
        }
        const key = JSON.stringify(before.value);
        if (!groups.has(key)) groups.set(key, { ids: [], value: before.value });
        groups.get(key).ids.push(view.id);
    }
    return { undoable, groups: [...groups.values()] };
};
