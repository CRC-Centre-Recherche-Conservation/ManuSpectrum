import {
    MAX_FILE_BYTES,
    decodeFile,
    sniff,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";

import type {
    ReadFailure,
    ReadSeries,
    Reading,
    Sniffed,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import type { Extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

/** Pure derivations of the reading panel. */
export type Role = "x" | "y" | "off";

export const MINI_WIDTH = 250;
export const MINI_HEIGHT = 64;
export const MINI_LEFT = 6;
export const MINI_TOP = 4;
export const MINI_POINTS = 200;
export const PREVIEW_ROWS = 6;

/** The X column is replaced by choosing another one, never cycled away. */
const NEXT_ROLE: Readonly<Record<Role, Role>> = { off: "y", y: "x", x: "x" };

export function rolesOf(reading: Reading, width: number): Role[] {
    return Array.from({ length: width }, (_, index) => {
        if (index === reading.xColumn) return "x";
        return reading.yColumns.includes(index) ? "y" : "off";
    });
}

/** The reading after a click on a column's role tag: off → Y → X, one X. */
export function cycleRole(reading: Reading, column: number): Reading {
    if (column === reading.xColumn) return reading;
    const role: Role = reading.yColumns.includes(column) ? "y" : "off";
    const next = NEXT_ROLE[role];
    const others = reading.yColumns.filter((index) => index !== column);
    if (next === "x") return { ...reading, xColumn: column, yColumns: others };
    const yColumns =
        next === "y" ? [...others, column].sort((a, b) => a - b) : others;
    return { ...reading, yColumns };
}

/** Every column but X, in file order. */
export function otherColumns(reading: Reading, width: number): number[] {
    return Array.from({ length: width }, (_, index) => index).filter(
        (index) => index !== reading.xColumn,
    );
}

/**
 * The first rows of the table. `series` holds one series per column of
 * `otherColumns`, in order; a missing value is an empty cell.
 */
export function tableRows(
    series: readonly ReadSeries[],
    reading: Reading,
    width: number,
    formatValue: (value: number) => string = String,
): string[][] {
    const reference = series[0];
    if (!reference) return [];
    const others = otherColumns(reading, width);
    const byColumn = new Map(
        series.map((entry, order) => [others[order], entry]),
    );
    return Array.from(
        { length: Math.min(PREVIEW_ROWS, reference.x.length) },
        (_, row) =>
            Array.from({ length: width }, (_, index) => {
                const value =
                    index === reading.xColumn
                        ? reference.x[row]
                        : byColumn.get(index)?.y[row];
                return value === undefined ? "" : formatValue(value);
            }),
    );
}

export function dividedBy100(series: readonly ReadSeries[]): ReadSeries[] {
    return series.map((entry) => ({
        ...entry,
        y: entry.y.map((value) => value / 100),
    }));
}

/** The path of a series in the mini frame, at most `MINI_POINTS` points. */
export function miniPath(
    series: ReadSeries | null,
    xs: Extent | null,
    ys: Extent | null,
): string {
    if (!series || !xs || !ys) return "";
    const step = Math.max(1, Math.ceil(series.x.length / MINI_POINTS));
    const xSpan = xs.max - xs.min || 1;
    const ySpan = ys.max - ys.min || 1;
    const points: string[] = [];
    for (let index = 0; index < series.x.length; index += step) {
        const px =
            MINI_LEFT + ((series.x[index] - xs.min) / xSpan) * MINI_WIDTH;
        const py =
            MINI_TOP +
            MINI_HEIGHT -
            ((series.y[index] - ys.min) / ySpan) * MINI_HEIGHT;
        points.push(
            `${points.length ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`,
        );
    }
    return points.join(" ");
}

export interface Bar {
    x: number;
    width: number;
}

/** The file's and the window's X ranges on one scale. */
export function rangeBars(
    file: Extent | null,
    window: Extent | null,
): { file: Bar; window: Bar | null; low: number; high: number } | null {
    if (!file) return null;
    const low = Math.min(file.min, window?.min ?? file.min);
    const high = Math.max(file.max, window?.max ?? file.max);
    const scale = high - low || 1;
    const place = (found: Extent): Bar => ({
        x: MINI_LEFT + ((found.min - low) / scale) * MINI_WIDTH,
        width: Math.max(2, ((found.max - found.min) / scale) * MINI_WIDTH),
    });
    return {
        file: place(file),
        window: window ? place(window) : null,
        low,
        high,
    };
}

export type Part = { text: string } | { name: string };

/** A translated sentence cut at its `%{name}` placeholders, for markup around them. */
export function splitPlaceholders(message: string): Part[] {
    return message
        .split(/(%\{\w+\})/)
        .filter((piece) => piece !== "")
        .map((piece) => {
            const found = /^%\{(\w+)\}$/.exec(piece);
            return found ? { name: found[1] } : { text: piece };
        });
}

/** Reads and sniffs a local file; `unreadable` when the browser cannot read it. */
export async function loadFile(
    file: File,
    columnName: (index: number) => string,
): Promise<
    { text: string; sniffed: Sniffed } | { failure: ReadFailure | "unreadable" }
> {
    if (file.size > MAX_FILE_BYTES) return { failure: "too-large" };
    let bytes: ArrayBuffer;
    try {
        bytes = await file.arrayBuffer();
    } catch {
        return { failure: "unreadable" };
    }
    const decoded = decodeFile(bytes);
    if ("failure" in decoded) return decoded;
    const found = sniff(decoded.text, columnName);
    if ("failure" in found) return found;
    return { text: decoded.text, sniffed: found };
}
