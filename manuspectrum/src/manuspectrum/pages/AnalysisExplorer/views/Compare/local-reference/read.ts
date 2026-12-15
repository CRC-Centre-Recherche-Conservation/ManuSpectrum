/**
 * Reads a reference spectrum from a local text file, in the browser.
 *
 * Nothing here touches the DOM or the network. `decodeFile` turns bytes into
 * text, `sniff` proposes how to read it, `readReference` applies a (possibly
 * corrected) reading. Line numbers (`skipLines`, `commentLines`) count
 * non-empty lines, the way `utils/xy-parser` counts rows.
 */
import XyParser from "utils/xy-parser";

export const MAX_FILE_BYTES = 5 * 1024 * 1024;
export const MAX_POINTS = 200_000;

const PREVIEW_ROWS = 6;
const SNIFF_LINES = 20;

export type Separator = "," | ";" | "\t" | "whitespace";

export interface Reading {
    separator: Separator;
    decimalComma: boolean;
    skipLines: number;
    xColumn: number;
    yColumns: number[];
    percent: boolean;
}

export interface Sniffed {
    reading: Reading;
    columns: string[];
    preview: number[][];
    commentLines: number;
    headerLine: boolean;
}

export type ReadFailure =
    | "empty"
    | "binary"
    | "too-large"
    | "no-numbers"
    | "too-many-points";

export interface ReadSeries {
    name: string;
    x: number[];
    y: number[];
}

type ColumnName = (index: number) => string;

const NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const DECIMAL_COMMA = /^-?\d+,\d+$/;
const defaultColumnName: ColumnName = (index) => `Column ${index + 1}`;

export function decodeFile(
    bytes: ArrayBuffer,
): { text: string } | { failure: ReadFailure } {
    if (bytes.byteLength > MAX_FILE_BYTES) return { failure: "too-large" };
    const view = new Uint8Array(bytes);
    let encoding = "utf-8";
    let offset = 0;
    if (view[0] === 0xef && view[1] === 0xbb && view[2] === 0xbf) {
        offset = 3;
    } else if (view[0] === 0xff && view[1] === 0xfe) {
        encoding = "utf-16le";
        offset = 2;
    } else if (view[0] === 0xfe && view[1] === 0xff) {
        encoding = "utf-16be";
        offset = 2;
    }
    const text = new TextDecoder(encoding).decode(view.subarray(offset));
    if (text.includes("\0")) return { failure: "binary" };
    if (text.trim() === "") return { failure: "empty" };
    return { text };
}

const nonEmptyLines = (text: string): string[] =>
    text.split(/\r\n|\n|\r/).filter((line) => line.trim() !== "");

const splitCells = (line: string, separator: Separator): string[] => {
    const cells =
        separator === "whitespace"
            ? line.trim().split(/\s+/)
            : line.split(separator).map((cell) => cell.trim());
    while (cells.length > 0 && cells[cells.length - 1] === "") cells.pop();
    return cells;
};

/**
 * Names from a header line. A whitespace header is split on tabs or runs of
 * two spaces first (names may hold a space) when that gives the data width,
 * else on every whitespace run.
 */
const headerNames = (
    line: string,
    separator: Separator,
    width: number,
): string[] => {
    if (separator !== "whitespace") return splitCells(line, separator);
    const wide = line.trim().split(/\t| {2,}/);
    if (wide.length === width) return wide.map((cell) => cell.trim());
    return splitCells(line, separator);
};

const toNumber = (cell: string, decimalComma: boolean): number => {
    const text = decimalComma ? cell.replace(",", ".") : cell;
    return NUMBER.test(text) ? Number(text) : NaN;
};

const isNumericCell = (cell: string, separator: Separator): boolean =>
    NUMBER.test(cell) || (separator !== "," && DECIMAL_COMMA.test(cell));

const numericCells = (line: string, separator: Separator): string[] | null => {
    const cells = splitCells(line, separator);
    if (cells.length < 2) return null;
    return cells.every((cell) => isNumericCell(cell, separator)) ? cells : null;
};

const SEPARATORS: Separator[] = [";", "\t", ",", "whitespace"];

/** First separator, in priority order, under which numeric rows appear. */
const chooseSeparator = (lines: string[]): Separator | null => {
    for (const separator of SEPARATORS) {
        if (lines.some((line) => numericCells(line, separator) !== null)) {
            return separator;
        }
    }
    return null;
};

/** Most frequent cell count among the numeric rows. */
const modalWidth = (rows: string[][]): number => {
    const counts = new Map<number, number>();
    for (const row of rows)
        counts.set(row.length, (counts.get(row.length) ?? 0) + 1);
    let best = 0;
    let bestCount = 0;
    for (const [width, count] of counts) {
        if (count > bestCount) {
            best = width;
            bestCount = count;
        }
    }
    return best;
};

export function sniff(
    text: string,
    columnName: ColumnName = defaultColumnName,
): Sniffed | { failure: ReadFailure } {
    const lines = nonEmptyLines(text);
    if (lines.length === 0) return { failure: "empty" };

    const candidates = lines.filter(
        (line) => !line.trimStart().startsWith("#"),
    );
    const separator = chooseSeparator(candidates.slice(0, SNIFF_LINES * 5));
    if (separator === null) return { failure: "no-numbers" };

    const firstData = lines.findIndex(
        (line) =>
            !line.trimStart().startsWith("#") &&
            numericCells(line, separator) !== null,
    );
    const dataRows = lines
        .slice(firstData, firstData + SNIFF_LINES)
        .map((line) => numericCells(line, separator))
        .filter((cells): cells is string[] => cells !== null);
    const width = modalWidth(dataRows);
    const decimalComma =
        separator !== "," &&
        dataRows.some((row) => row.some((cell) => DECIMAL_COMMA.test(cell)));

    const before = lines.slice(0, firstData);
    const last = before[before.length - 1];
    const headerLine = last !== undefined && !last.trimStart().startsWith("#");
    const commentLines = headerLine ? before.length - 1 : before.length;
    const headerCells = headerLine ? headerNames(last, separator, width) : [];

    const columns = Array.from({ length: width }, (_, index) =>
        headerCells[index] ? headerCells[index] : columnName(index),
    );
    const preview = dataRows
        .filter((row) => row.length === width)
        .slice(0, PREVIEW_ROWS)
        .map((row) => row.map((cell) => toNumber(cell, decimalComma)));

    return {
        reading: {
            separator,
            decimalComma,
            skipLines: commentLines + (headerLine ? 1 : 0),
            xColumn: 0,
            yColumns: [1],
            percent: false,
        },
        columns,
        preview,
        commentLines,
        headerLine,
    };
}

/**
 * Rewrites the data lines so the parser sees one explicit separator: decimal
 * commas become points (never when the separator is a comma) and whitespace
 * runs become tabs. Lines before `skipLines` are kept as they are.
 */
const prepare = (lines: string[], reading: Reading): string => {
    const { separator, decimalComma, skipLines } = reading;
    return lines
        .map((line, index) => {
            if (index < skipLines) return line;
            let out = line;
            if (decimalComma && separator !== ",") {
                out = out.replace(/(\d),(\d)/g, "$1.$2");
            }
            if (separator === "whitespace")
                out = out.trim().replace(/\s+/g, "\t");
            return out;
        })
        .join("\n");
};

export function readReference(
    text: string,
    reading: Reading,
    columnName: ColumnName = defaultColumnName,
): { series: ReadSeries[] } | { failure: ReadFailure } {
    const lines = nonEmptyLines(text);
    if (lines.length === 0) return { failure: "empty" };

    const delimiter =
        reading.separator === "whitespace" ? "\t" : reading.separator;
    const parsed = XyParser.parse(prepare(lines, reading), {
        delimiterCharacter: delimiter,
        headerFixedLines: String(reading.skipLines),
        xColumnIndex: reading.xColumn,
    });
    if (parsed.x.length === 0) return { failure: "no-numbers" };
    if (parsed.x.length > MAX_POINTS) return { failure: "too-many-points" };

    // The parser returns every column but X, in file order, as `ys`.
    const columns = "ys" in parsed ? parsed.ys : [parsed.y];
    const lastSkipped = lines[reading.skipLines - 1];
    const headerCells =
        lastSkipped !== undefined && !lastSkipped.trimStart().startsWith("#")
            ? headerNames(lastSkipped, reading.separator, columns.length + 1)
            : [];
    const divisor = reading.percent ? 100 : 1;

    const series: ReadSeries[] = [];
    for (const column of reading.yColumns) {
        if (column === reading.xColumn) continue;
        const values = columns[column < reading.xColumn ? column : column - 1];
        if (!values) continue;
        const x: number[] = [];
        const y: number[] = [];
        parsed.x.forEach((xi, row) => {
            const yi = values[row] / divisor;
            if (Number.isFinite(xi) && Number.isFinite(yi)) {
                x.push(xi);
                y.push(yi);
            }
        });
        if (x.length > 0) {
            series.push({
                name: headerCells[column] || columnName(column),
                x,
                y,
            });
        }
    }
    return series.length > 0 ? { series } : { failure: "no-numbers" };
}
