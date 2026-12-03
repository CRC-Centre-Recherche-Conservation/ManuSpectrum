import { t, tv } from "../i18n";
import { familyLabel } from "../measurement-files/review-step";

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

const SOURCES = {
    existing: ["acClaimSourceExisting", "existing analysis"],
    table: ["acClaimSourceTable", "table"],
    header: ["acClaimSourceHeader", "file header"],
    name: ["acClaimSourceName", "file name"],
    annotations: ["acClaimSourceAnnotations", "annotation export"],
    images: ["acClaimSourceImages", "image files"],
    campaign: ["acClaimSourceCampaign", "campaign"],
};

const COLUMNS = {
    code: ["acColumnCode", "Lab code"],
    kind: ["acColumnKind", "Kind of measurement"],
    technique: ["acColumnTechnique", "Technique"],
    folio: ["acColumnFolio", "Folio or view"],
    date: ["acColumnDate", "Measurement date"],
    files: ["acColumnFiles", "Files"],
    component: ["acColumnComponent", "Component"],
    sample: ["acColumnSample", "Sample taken"],
    position: ["acColumnPosition", "Position on the image"],
    state: ["acColumnState", "State"],
    word: ["acCellFieldWord", "Lab word"],
};

const has = (table, key) => Object.prototype.hasOwnProperty.call(table, key);
const pair = (table, key) => (has(table, key) ? table[key] : null);
const lookup = (entry) => (entry ? t(entry[0], entry[1]) : null);

/** The label of a column (or of the `word` field): its key when the table does not know it. */
export const columnLabel = (key) => lookup(pair(COLUMNS, key)) || key;

/** `text`, `family`, `folio`, `date`, `sample` or `none` (`position`, `instrument`, `file`: not edited in the grid). */
export const editorOf = (field) =>
    has(EDITORS, field) ? EDITORS[field] : "none";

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

const placed = (value) =>
    isObject(value) && (value.shape === "point" || value.shape === "rect");

const sampleText = (value, context) => {
    if (value === true) return t("acCellYes", "yes");
    if (value === false) return t("acCellNo", "no");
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
 * « yes » or the name of a stored sample, « placed » or « no position », the
 * words joined. A value is text, whatever it holds. `context.samples` maps a
 * stored sample's id to its name.
 */
export const cellText = (field, cell, context) => {
    const value = cell ? cell.value : null;
    if (field === "position") {
        return placed(value)
            ? t("acPositionPlaced", "placed")
            : t("acPositionNone", "no position");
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

const codeOf = (row) => {
    const text = cellText("code", row.cells && row.cells.code);
    return text || "—";
};

/** The head of a « why » line: « {field} of {code}: {degree} ». */
export const whyHead = (row, field) =>
    tv("acWhyHead", "{field} of {code}: {degree}", {
        field: columnLabel(field),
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
    const source = lookup(pair(SOURCES, claim.source));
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
