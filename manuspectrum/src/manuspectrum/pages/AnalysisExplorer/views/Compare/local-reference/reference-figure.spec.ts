// @vitest-environment node
import { describe, expect, it } from "vitest";

import { referenceDash } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/rules.ts";
import { withReferences } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/reference-figure.ts";
import {
    exportFigure,
    multiplesFigure,
    stackedFigure,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop-figure.ts";
import { curvePaint } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

import type { DrawnReference } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/reference-figure.ts";
import type {
    FigureCurve,
    FigureInput,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop-figure.ts";
import type { CurveState } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";
import type { PlotTheme } from "@/manuspectrum/pages/AnalysisExplorer/xy/plot-theme.ts";

const THEME: PlotTheme = {
    series: Array.from({ length: 12 }, (_, index) => `#s${index}`),
    focus: ["#f1", "#f2", "#f3", "#f4"],
    element: Array.from({ length: 10 }, (_, index) => `#e${index}`),
    context: "#999999",
    ink: "#000000",
    inkMuted: "#444444",
    border: "#eeeeee",
    borderHover: "#dddddd",
    background: "#ffffff",
    surface: "#ffffff",
    fontBody: "Sora",
    fontMono: "JetBrains Mono",
};

const LABELS = {
    group: "Reference <spectra>",
    hover: (number: number, name: string) => `R${number} · ${name}`,
};

function curve(slot: number, y: number[]): FigureCurve {
    return {
        slot,
        order: slot,
        rank: 0,
        label: `A${slot + 1} · S${slot}.csv`,
        fileName: `S${slot}.csv`,
        analysis: `Analysis ${slot}`,
        x: y.map((_, index) => index),
        y,
        yRange: { min: Math.min(...y), max: Math.max(...y), count: y.length },
    };
}

function input(
    curves: FigureCurve[],
    overrides: Partial<FigureInput> = {},
): FigureInput {
    return {
        curves,
        states: curves.map(() => "plain"),
        theme: THEME,
        lang: "en",
        titles: { x: "Energy (keV)", y: "Counts", offset: "Counts (offset)" },
        xReversed: false,
        width: 800,
        height: 400,
        ...overrides,
    };
}

function reference(number: number, name = `Ref ${number}`): DrawnReference {
    return { number, name, x: [0, 1, 2], y: [5, 6, 7], percent: false };
}

describe("withReferences", () => {
    it("appends reference traces after the Selection's", () => {
        const given = input([curve(0, [1, 2, 3]), curve(1, [2, 3, 4])]);
        const figure = withReferences(
            stackedFigure(given, false),
            given,
            [reference(1)],
            "overlay",
            LABELS,
        );
        expect(figure.data).toHaveLength(3);
        expect(figure.data[2].meta).toEqual({ reference: 1 });
        expect(figure.data[2].showlegend).toBe(false);
        expect(figure.data[2].line).toMatchObject({
            color: "#000000",
            width: 1.75,
            dash: referenceDash(1),
        });
        expect(figure.order).toEqual([0, 1]);
        const notes = figure.layout.annotations as { text: string }[];
        expect(notes.at(-1)?.text).toBe("R1");
        expect(figure.follows).toHaveLength(notes.length);
        expect(figure.shown.at(-1)).toEqual({ on: 1, off: 1 });
        expect(figure.follows.at(-1)).toEqual([]);
    });

    it("repeats every reference in every panel", () => {
        const given = input([
            curve(0, [1, 2, 3]),
            curve(1, [2, 3, 4]),
            curve(2, [3, 4, 5]),
        ]);
        const figure = withReferences(
            multiplesFigure(given),
            given,
            [reference(2)],
            "multiples",
            LABELS,
        );
        const drawn = figure.data.slice(3);
        expect(drawn.map((trace) => [trace.xaxis, trace.yaxis])).toEqual([
            ["x", "y"],
            ["x2", "y2"],
            ["x3", "y3"],
        ]);
        expect(figure.order).toHaveLength(3);
        expect(figure.layout.annotations).toHaveLength(
            (multiplesFigure(given).layout.annotations ?? []).length,
        );
    });

    it("draws references unlifted under the Offset stack", () => {
        const given = input([curve(0, [0, 1, 2]), curve(1, [0, 1, 2])], {
            floor: { min: 0, max: 1, count: 3 },
        });
        const plain = stackedFigure({ ...given, floor: null }, true);
        const figure = withReferences(
            stackedFigure(given, true),
            given,
            [reference(1)],
            "offset",
            LABELS,
        );
        const lifted = (figure.data[0].y as number[])[0];
        expect(lifted).toBeGreaterThan(1);
        expect((plain.data[0].y as number[])[0]).toBe(0);
        expect(figure.data[2].y).toEqual([5, 6, 7]);
    });

    it("escapes reference names in hover text and labels", () => {
        const given = input([curve(0, [1, 2, 3])]);
        const name = "<img src=x onerror=alert(1)> %{x}";
        const figure = withReferences(
            stackedFigure(given, false),
            given,
            [reference(1, name)],
            "overlay",
            LABELS,
        );
        const trace = figure.data[1];
        expect(trace.hovertemplate).toContain("&lt;img src=x");
        expect(trace.hovertemplate).toContain("%&#123;x}");
        expect(trace.hovertemplate).not.toContain("<img");
        expect(trace.name).toContain("&lt;img");
        expect(trace.name).not.toContain("<img");
    });

    it("exports references in their own legend group", () => {
        const given = input([curve(0, [1, 2]), curve(1, [1, 2])]);
        const figure = withReferences(
            stackedFigure(given, false),
            given,
            [reference(1)],
            "overlay",
            LABELS,
        );
        const paint = (colour: string) => ({
            colour,
            dash: "solid" as const,
            width: 2.5,
            opacity: 1,
            hover: true,
        });
        const exported = exportFigure(
            figure,
            [paint("#111111"), paint("#222222")],
            THEME,
            { title: "t", source: "s" },
            undefined,
            LABELS.group,
        );
        expect(exported.data[2].legendgroup).toBe("references");
        expect(exported.data[2].legendgrouptitle).toEqual({
            text: "Reference &lt;spectra&gt;",
        });
        expect(exported.data[2].showlegend).toBe(true);
        expect(exported.data[2].line).toMatchObject({ color: "#000000" });
        expect(exported.data[0].legendgroup).toBe("slot-0");
    });
});

describe("reference paints", () => {
    it("no reference dash is a dash a Selection curve can take", () => {
        const states: CurveState[] = [
            "plain",
            "emphasised",
            "dimmed",
            "hidden",
        ];
        const selection = new Set<string>();
        for (let order = 0; order < 36; order += 1) {
            for (const state of states) {
                selection.add(
                    curvePaint(THEME, { ...curve(order, [1, 2]), order }, state)
                        .dash,
                );
            }
        }
        for (let number = 1; number <= 5; number += 1) {
            expect(selection.has(referenceDash(number))).toBe(false);
        }
    });
});

describe("exportFigure with references", () => {
    it("lists each reference once across panels", () => {
        const given = input([
            curve(0, [1, 2, 3]),
            curve(1, [2, 3, 4]),
            curve(2, [3, 4, 5]),
        ]);
        const figure = withReferences(
            multiplesFigure(given),
            given,
            [reference(1), reference(2)],
            "multiples",
            LABELS,
        );
        const paint = {
            colour: "#111111",
            dash: "solid" as const,
            width: 2.5,
            opacity: 1,
            hover: true,
        };
        const exported = exportFigure(
            figure,
            [paint, paint, paint],
            THEME,
            { title: "t", source: "s" },
            undefined,
            LABELS.group,
        );
        const drawn = exported.data.slice(3);
        expect(drawn).toHaveLength(6);
        expect(drawn.filter((trace) => trace.showlegend)).toHaveLength(2);
    });
});

describe("references and the hover mode", () => {
    it("counts the references with the curves: twelve curves and a reference draw closest", () => {
        const curves = Array.from({ length: 12 }, (_, index) =>
            curve(index, [1, 2, 3]),
        );
        const alone = input(curves);
        expect(stackedFigure(alone, false).layout.hovermode).toBe("x unified");
        const given = input(curves, { references: [reference(1)] });
        expect(stackedFigure(given, false).layout.hovermode).toBe("closest");
        const figure = withReferences(
            stackedFigure(given, false),
            given,
            [reference(1)],
            "overlay",
            LABELS,
        );
        const template = figure.data.at(-1)?.hovertemplate as string;
        expect(template).toContain("<br>");
    });
});

describe("references on a log axis", () => {
    it("lays a reference like the Selection's traces and counts it in the range", () => {
        const drawn = { ...reference(1), y: [0, 10, 100000] };
        const given = input([curve(0, [1, 10, 100])], {
            yLog: true,
            references: [drawn],
        });
        const figure = withReferences(
            stackedFigure(given, false),
            given,
            [drawn],
            "overlay",
            LABELS,
        );
        const trace = figure.data.at(-1) as unknown as {
            y: number[];
            customdata: number[];
        };
        expect(trace.customdata).toEqual([0, 10, 100000]);
        expect(trace.y.every((value) => value > 0)).toBe(true);
        const axis = figure.layout.yaxis as unknown as {
            type: string;
            tickvals: number[];
        };
        expect(axis.type).toBe("log");
        expect(Math.max(...axis.tickvals)).toBeGreaterThanOrEqual(100000);
        expect(
            (figure.data.at(-1)?.hovertemplate as string).includes(
                "customdata",
            ),
        ).toBe(true);
    });
});
