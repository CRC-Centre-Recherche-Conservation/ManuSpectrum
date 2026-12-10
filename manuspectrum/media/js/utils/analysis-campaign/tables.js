import { t, tv } from "../i18n";
import { fieldLabel } from "./labels";
import { FIELD_CHOICES } from "./to-decide";

/** The sheet lines a header decision may name: 1 to this number (`TABLE_HEADER_MAX_LINE` of the server). */
const HEADER_LINES = 20;

/** The value of the column select that leaves a column out. */
export const IGNORE_CHOICE = "ignore";

const ERROR_TEXTS = {
    unreadable_table: ["acTableUnreadable", "This table could not be read."],
    table_too_long: [
        "acTableTooLong",
        "This table has too many lines to be read.",
    ],
    table_too_wide: [
        "acTableTooWide",
        "This table has too many columns to be read.",
    ],
    staged_missing: [
        "acTableMissing",
        "This file is no longer held: deposit it again.",
    ],
};

const errorText = (code) => {
    const entry = Object.prototype.hasOwnProperty.call(ERROR_TEXTS, code)
        ? ERROR_TEXTS[code]
        : ERROR_TEXTS.unreadable_table;
    return t(entry[0], entry[1]);
};

const columnOf = (column) => {
    const mapped = Boolean(column.field);
    const status = mapped ? "mapped" : column.ignored ? "ignored" : "unknown";
    return {
        header: column.header,
        key: column.key,
        status,
        fieldLabel: mapped ? fieldLabel(column.field) : "",
        choosable: column.key !== null && column.key !== undefined,
        choice: mapped ? column.field : column.ignored ? IGNORE_CHOICE : "",
    };
};

/**
 * One table of `GET tables` as the screen shows it: its first sheet lines
 * (`{number, cells, header, selectable}`; a decision may name a header line
 * from 1 to 20 only), its columns (`{header, key, status, fieldLabel,
 * choosable, choice}`, `status` `mapped` | `ignored` | `unknown`;
 * `choosable` false when the header is too long for a decision) and the
 * sentence of the columns it recognised. A table with an `error` code has
 * `errorText`, no lines and no summary.
 */
export const tableView = (table) => {
    const error = table.error || null;
    const numbers = table.line_numbers || [];
    return {
        item: table.item,
        name: table.name,
        error,
        errorText: error ? errorText(error) : "",
        lines: error
            ? []
            : (table.lines || []).map((cells, at) => ({
                  number: numbers[at],
                  cells,
                  header: numbers[at] === table.header_line,
                  selectable: numbers[at] >= 1 && numbers[at] <= HEADER_LINES,
              })),
        columns: error ? [] : (table.columns || []).map(columnOf),
        summary: error
            ? null
            : tv(
                  "acResultColumns",
                  "{recognised} columns recognised out of {total}",
                  { recognised: table.recognised, total: table.total },
              ),
    };
};

/** The decision that takes sheet line *line* as the header of *table*, named by its item (its file name when it has none). */
export const headerBody = (table, line) => ({
    kind: "table_header",
    key: table.item ?? table.name,
    action: "set",
    value: String(line),
});

/**
 * The decision for a column of `tableView` and a *choice* of its select (a
 * field or `ignore`), `null` for no choice or a header too long to name.
 */
export const columnBody = (column, choice) => {
    if (!choice || !column.choosable) return null;
    if (choice === IGNORE_CHOICE) {
        return {
            kind: "unknown_column",
            key: column.key,
            action: "ignore",
        };
    }
    return FIELD_CHOICES.includes(choice)
        ? {
              kind: "unknown_column",
              key: column.key,
              action: "map",
              value: choice,
          }
        : null;
};

/** The options of a column select: the fields a column can be placed on, then leaving it out. */
export const columnChoices = () => [
    ...FIELD_CHOICES.map((value) => ({ value, text: fieldLabel(value) })),
    {
        value: IGNORE_CHOICE,
        text: t("acColumnIgnore", "Leave this column out"),
    },
];
