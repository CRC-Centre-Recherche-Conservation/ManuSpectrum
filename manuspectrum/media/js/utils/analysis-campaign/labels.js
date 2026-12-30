import { t } from "../i18n";

/**
 * The words every screen of the campaign uses for a field of a row and for a
 * source of a value: one table here, so the table, the questions, the plan,
 * the settings and the « why » lines say the same thing.
 */

/**
 * Per field: `[translation key, English]` of the column that shows it and,
 * for a field whose cell holds something else than the column's name says,
 * the same pair of the word to use where the cell is edited or explained.
 */
const FIELDS = {
    code: ["acColumnCode", "Laboratory code"],
    technique: ["acColumnTechnique", "Technique"],
    folio: ["acColumnFolio", "Folio or view"],
    date: ["acColumnDate", "Measurement date"],
    word: ["acColumnComponent", "Component", ["acLabWord", "Zone"]],
    sample: ["acColumnSampling", "Sample"],
    type: ["acColumnAnalysisType", "Analysis type"],
    position: ["acColumnPosition", "Position on the image"],
    point: ["acFieldPoint", "Measurement spot"],
    note: ["acFieldNote", "Note"],
    instrument: ["acFieldInstrument", "Instrument used"],
    file: ["acFieldFile", "File"],
    date_end: ["acFieldDateEnd", "End date"],
    operators: ["acFieldOperators", "Operators"],
    place: ["acFieldPlace", "Place"],
    target: ["acColumnComponent", "Component"],
};

const SOURCES = {
    existing: ["acClaimSourceExisting", "existing analysis"],
    table: ["acClaimSourceTable", "table"],
    header: ["acClaimSourceHeader", "file header"],
    name: ["acClaimSourceName", "file name"],
    annotations: ["acClaimSourceAnnotations", "Annotate-On export"],
    images: ["acClaimSourceImages", "image files"],
    campaign: ["acClaimSourceCampaign", "campaign"],
};

const SOURCES_WITH_ARTICLE = {
    existing: ["acSourceExisting", "the existing analysis"],
    typed: ["acSourceTyped", "manual entry"],
    table: ["acSourceTable", "the table"],
    header: ["acSourceHeader", "the file headers"],
    name: ["acSourceName", "the file names"],
    annotations: ["acSourceAnnotations", "the Annotate-On export"],
    images: ["acSourceImages", "the images"],
    campaign: ["acSourceCampaign", "the campaign"],
};

/** Whether *table* holds *key* itself (never one it inherits). */
export const has = (table, key) =>
    Object.prototype.hasOwnProperty.call(table, key);

const entryOf = (table, key) => (has(table, key) ? table[key] : null);

/**
 * The text of *key* in a table of `[translation key, English]` pairs, the key
 * as written when the table lacks it.
 */
export const labelOf = (table, key) => {
    const entry = entryOf(table, key);
    return entry ? t(entry[0], entry[1]) : String(key);
};

/**
 * The label of a field of a row (`code`, `date`, `word`…) or of the analysis
 * a plan compares (`date_end`, `operators`, `place`, `target`): the name of the column
 * of the table that shows it, the field's own name when it has none. With
 * `cell` (the editor and the « why » line of one cell) the word of the cell:
 * « Lab word » for `word`, the column's name for every other field.
 */
export const fieldLabel = (field, { cell = false } = {}) => {
    const entry = entryOf(FIELDS, field);
    const word = cell && entry && entry[2];
    if (word) return t(word[0], word[1]);
    return labelOf(FIELDS, field);
};

/**
 * The label of a source of a value (`table`, `header`, `name`…): the bare word
 * (`""` for a typed value, which needs none), or with `article` the form a
 * sentence reads (« Keep the table »; the source's own name when unknown).
 */
export const sourceLabel = (source, { article = false } = {}) => {
    const entry = entryOf(article ? SOURCES_WITH_ARTICLE : SOURCES, source);
    if (entry) return t(entry[0], entry[1]);
    return article ? String(source) : "";
};

/** A yes or a no, as the cells of the table say it. */
export const booleanLabel = (value) =>
    value ? t("acCellYes", "yes") : t("acCellNo", "no");
