import type { Extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

export type RangeFit = "covers" | "partial" | "none";

/** Five dash-dot patterns, none shared with the Selection's `DASHES`. */
export const REFERENCE_DASHES: readonly string[] = [
    "10px,3px,2px,3px",
    "12px,3px,2px,3px,2px,3px",
    "8px,3px,2px,3px",
    "14px,4px,2px,4px",
    "10px,4px,3px,4px,2px,4px",
];

export function referenceDash(number: number): string {
    const index = Math.max(0, Math.floor(number) - 1);
    return REFERENCE_DASHES[index % REFERENCE_DASHES.length];
}

export function rangeFit(file: Extent | null, window: Extent | null): RangeFit {
    if (!file) return "none";
    if (!window) return "covers";
    if (file.max < window.min || file.min > window.max) return "none";
    return file.min <= window.min && file.max >= window.max
        ? "covers"
        : "partial";
}

/** True when the file looks like percent (2 < max <= 110) and the window plots 0–1 data. */
export function suggestPercent(
    fileYMax: number | null,
    windowYMax: number | null,
): boolean {
    return (
        fileYMax !== null &&
        windowYMax !== null &&
        fileYMax > 2 &&
        fileYMax <= 110 &&
        windowYMax <= 2
    );
}
