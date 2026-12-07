import { t, tv } from "../i18n";
import { FAMILY_LABELS } from "../measurement-files/recognised";
import { familyLabel } from "../measurement-files/review-step";
import { stateOf } from "./image-list";
import { booleanLabel, fieldLabel, has, sourceLabel } from "./labels";

const EDITORS = {
    code: "text",
    word: "text",
    point: "text",
    note: "text",
    technique: "family",
    folio: "folio",
    date: "date",
    sample: "sample",
};

const DEGREES = {
    read: ["acDegreeRead", "read"],
    deduced: ["acDegreeDeduced", "deduced"],
    assumed: ["acDegreeAssumed", "assumed"],
    typed: ["acDegreeTyped", "typed"],
};

const COLUMNS = {
    kind: ["acColumnKind", "Kind of measurement"],
    files: ["acColumnFiles", "Files"],
    state: ["acColumnState", "State"],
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

/** `text`, `family`, `folio`, `date`, `sample` or `none` (`position`, `instrument`, `file`: not edited in the grid). */
export const editorOf = (field) =>
    has(EDITORS, field) ? EDITORS[field] : "none";

const DECISION_FIELDS = ["technique", "folio", "word"];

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
    stored: () => t("acPositionStored", "stored"),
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
 * (read off the cell when absent).
 */
export const cellText = (field, cell, context) => {
    const value = cell ? cell.value : null;
    if (field === "position") {
        const state =
            (context && context.placement) ||
            stateOf({ cells: { position: cell } });
        return (POSITION_TEXT[state] || POSITION_TEXT.to_place)();
    }
    if (value === null || value === undefined) return "";
    if (field === "technique") return familyLabel(value);
    if (field === "date") return dateText(value);
    if (field === "sample") return sampleText(value, context);
    if (Array.isArray(value)) return value.join(", ");
    return typeof value === "string" ? value : JSON.stringify(value);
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
        rule: claim.rule ? ` — ${claim.rule}` : "",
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
                "The sources disagree on this value: nothing is changed without you.",
            ),
            winner: false,
            conflict: true,
        });
    }
    return lines;
};

/** The choices of a sample editor: not stated, a sample, no sample, then each stored one (`samples` of `GET targets`). */
export const sampleChoices = (samples) => [
    { value: "", label: t("acSampleUnset", "Not stated") },
    { value: "yes", label: t("acSampleYes", "Take a sample") },
    { value: "no", label: t("acSampleNo", "No sample") },
    ...(samples || []).map((sample) => ({
        value: sample.id,
        label: sample.name,
    })),
];

/** The choices of a technique-family editor: an empty one, then every family. */
export const familyChoices = () => [
    { value: "", label: "" },
    ...Object.keys(FAMILY_LABELS).map((family) => ({
        value: family,
        label: familyLabel(family),
    })),
];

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
