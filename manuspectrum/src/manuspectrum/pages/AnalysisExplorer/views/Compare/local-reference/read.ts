/**
 * Reads a reference spectrum from a local text file, in the browser.
 *
 * Nothing here touches the DOM or the network. `decodeFile` turns bytes into
 * text, `sniff` proposes how to read it, `readReference` applies a (possibly
 * corrected) reading.
 *
 * Line numbers (`skipLines`, `commentLines`) count the lines that hold at
 * least one non-empty cell under the reading's separator; a line made only of
 * separators is blank. `readReference` hands the parser only the lines after
 * `skipLines` and tells it to skip none, so the two counts never meet. Cells
 * are split by PapaParse, one line at a time, as the parser splits them, so
 * quotes mean the same in `sniff` and in the series.
 *
 * A data row has a numeric X cell (column 0 when sniffing) and at least one
 * other cell that is numeric or a placeholder (`NaN`, `-`, `NA`); empty cells
 * and placeholders become NaN and are dropped from the series. The
 * header is the last line before the data whose width is the data width and
 * which is not a data row; any other line before the data is a comment.
 */
import Papa from "papaparse";
import XyParser from "utils/xy-parser";

export const MAX_FILE_BYTES = 5 * 1024 * 1024;
export const MAX_POINTS = 200_000;

const PREVIEW_ROWS = 6;
const SNIFF_LINES = 20;
const VOTE_LINES = 100;
const SCAN_LINES = 1000;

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
    /** The file column this series was read from. */
    column: number;
    x: number[];
    y: number[];
}

type ColumnName = (index: number) => string;

const NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const DECIMAL_COMMA = /^[+-]?\d+,\d+([eE][+-]?\d+)?$/;
const PLACEHOLDER = /^(nan|na|n\/a|-+)$/i;
const COMMA_BETWEEN_DIGITS = /\d,\d/;

const decoderFor = (encoding: string, fatal: boolean) =>
    new TextDecoder(encoding, { fatal });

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
    const body = view.subarray(offset);
    let text: string;
    try {
        text = decoderFor(encoding, true).decode(body);
    } catch {
        text = decoderFor("windows-1252", false).decode(body);
    }
    if (text.includes("\0")) return { failure: "binary" };
    if (text.trim() === "") return { failure: "empty" };
    return { text };
}

const textLines = (text: string): string[] =>
    text.split(/\r\n|\n|\r/).filter((line) => line.trim() !== "");

const isComment = (line: string): boolean => line.trimStart().startsWith("#");

/** Cells of one line, trailing empty cells dropped. */
const splitCells = (line: string, separator: Separator): string[] => {
    let cells: string[];
    if (separator === "whitespace") {
        cells = line.trim().split(/\s+/);
    } else {
        const rows = Papa.parse(line, { delimiter: separator }).data;
        cells = (rows[0] ?? []).map((cell) => cell.trim());
    }
    while (cells.length > 0 && cells[cells.length - 1] === "") cells.pop();
    return cells;
};

/** A line made only of separators and blanks. */
const isBlank = (line: string, separator: Separator): boolean =>
    separator === "whitespace"
        ? line.trim() === ""
        : line.split(separator).every((cell) => cell.trim() === "");

/** The lines of a text that count, under one separator. */
const countedLines = (text: string, separator: Separator): string[] =>
    textLines(text).filter((line) => !isBlank(line, separator));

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

/** The names a line gives the columns, or null when it is not a header of `width` columns. */
const headerOf = (
    line: string | undefined,
    separator: Separator,
    width: number,
): string[] | null => {
    if (line === undefined || isComment(line)) return null;
    if (dataCells(line, separator) !== null) return null;
    const names = headerNames(line, separator, width);
    return names.length === width ? names : null;
};

const toNumber = (cell: string, decimalComma: boolean): number => {
    const text =
        decimalComma && DECIMAL_COMMA.test(cell)
            ? cell.replace(",", ".")
            : cell;
    return NUMBER.test(text) ? Number(text) : NaN;
};

const isNumericCell = (cell: string, separator: Separator): boolean =>
    NUMBER.test(cell) || (separator !== "," && DECIMAL_COMMA.test(cell));

/** The cells of a data row, or null when the line is not one. */
const dataCells = (line: string, separator: Separator): string[] | null => {
    if (isComment(line)) return null;
    const cells = splitCells(line, separator);
    if (cells.length < 2 || !isNumericCell(cells[0], separator)) return null;
    const others = cells.slice(1);
    const filled = (cell: string) =>
        isNumericCell(cell, separator) || PLACEHOLDER.test(cell);
    return others.every((cell) => cell === "" || filled(cell)) &&
        others.some(filled)
        ? cells
        : null;
};

const SEPARATORS: Separator[] = [";", "\t", ",", "whitespace"];

/** The separator under which most of the first lines are data rows. */
const chooseSeparator = (text: string): Separator | null => {
    let best: Separator | null = null;
    let bestCount = 0;
    for (const separator of SEPARATORS) {
        const count = countedLines(text, separator)
            .filter((line) => !isComment(line))
            .slice(0, VOTE_LINES)
            .filter((line) => dataCells(line, separator) !== null)
            .slice(0, SNIFF_LINES).length;
        if (count > bestCount) {
            best = separator;
            bestCount = count;
        }
    }
    return best;
};

/**
 * The column names under a reading: the header line (the last skipped line)
 * when it names every column of the first data row, else `columnName`.
 * Empty when no line after `skipLines` is a data row.
 */
export function columnNames(
    text: string,
    reading: Reading,
    columnName: ColumnName,
): string[] {
    const lines = countedLines(text, reading.separator);
    const row = lines[reading.skipLines];
    const cells = row === undefined ? null : dataCells(row, reading.separator);
    if (!cells) return [];
    const names =
        reading.skipLines > 0
            ? headerOf(
                  lines[reading.skipLines - 1],
                  reading.separator,
                  cells.length,
              )
            : null;
    return cells.map((_, index) => names?.[index] || columnName(index));
}

export function sniff(
    text: string,
    columnName: ColumnName,
): Sniffed | { failure: ReadFailure } {
    if (textLines(text).length === 0) return { failure: "empty" };
    const separator = chooseSeparator(text);
    if (separator === null) return { failure: "no-numbers" };

    const lines = countedLines(text, separator);
    const scan = lines.slice(0, SCAN_LINES);
    const rows = scan.map((line) => dataCells(line, separator));
    // A lone numeric-looking line among metadata is not where the data starts.
    let firstData = rows.findIndex(
        (row, i) => row !== null && rows[i + 1] !== null && i + 1 < rows.length,
    );
    if (firstData < 0) firstData = rows.findIndex((row) => row !== null);
    if (firstData < 0) return { failure: "no-numbers" };

    const width = (rows[firstData] as string[]).length;
    const decimalComma =
        separator !== "," &&
        lines
            .slice(firstData)
            .some(
                (line) => !isComment(line) && COMMA_BETWEEN_DIGITS.test(line),
            );

    const before = lines.slice(0, firstData);
    const last = before[before.length - 1];
    const lastNames = headerOf(last, separator, width);
    const headerLine = lastNames !== null;
    const commentLines = headerLine ? before.length - 1 : before.length;

    const columns = Array.from({ length: width }, (_, index) =>
        lastNames?.[index] ? lastNames[index] : columnName(index),
    );
    const preview: number[][] = [];
    for (
        let i = firstData;
        i < rows.length && preview.length < PREVIEW_ROWS;
        i++
    ) {
        const row = rows[i];
        if (row) preview.push(row.map((cell) => toNumber(cell, decimalComma)));
    }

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
 * Rewrites data lines so the parser sees one explicit separator: decimal
 * commas become points (never when the separator is a comma) and whitespace
 * runs become tabs.
 */
const prepare = (lines: string[], reading: Reading): string => {
    const { separator, decimalComma } = reading;
    return lines
        .map((line) => {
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
    columnName: ColumnName,
): { series: ReadSeries[] } | { failure: ReadFailure } {
    const lines = countedLines(text, reading.separator);
    if (lines.length === 0) return { failure: "empty" };

    const delimiter =
        reading.separator === "whitespace" ? "\t" : reading.separator;
    const parsed = XyParser.parse(
        prepare(lines.slice(reading.skipLines), reading),
        {
            delimiterCharacter: delimiter,
            headerFixedLines: "0",
            xColumnIndex: reading.xColumn,
        },
    );
    if (parsed.x.length === 0) return { failure: "no-numbers" };
    if (parsed.x.length > MAX_POINTS) return { failure: "too-many-points" };

    // The parser returns every column but X, in file order, as `ys`.
    const columns = "ys" in parsed ? parsed.ys : [parsed.y];
    const lastSkipped = lines[reading.skipLines - 1];
    const headerCells =
        headerOf(lastSkipped, reading.separator, columns.length + 1) ?? [];
    const divisor = reading.percent ? 100 : 1;

    const series: ReadSeries[] = [];
    for (const column of new Set(reading.yColumns)) {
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
                column,
                x,
                y,
            });
        }
    }
    return series.length > 0 ? { series } : { failure: "no-numbers" };
}
