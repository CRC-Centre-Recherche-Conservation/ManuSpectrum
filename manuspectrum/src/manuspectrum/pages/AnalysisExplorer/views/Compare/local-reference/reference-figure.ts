import {
    endPoint,
    hoverModeFor,
    visibleCurveCount,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";
import { referenceDash } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/rules.ts";
import {
    closestHoverLine,
    escapePlotlyText,
    unifiedHoverLine,
} from "@/manuspectrum/pages/AnalysisExplorer/xy/plot-theme.ts";
import { annotationLogY } from "utils/xy-scale";

import type { Layout, PlotData } from "plotly.js";
import type {
    Figure,
    FigureInput,
    Trace,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop-figure.ts";

/** A local reference ready to draw: `y` is already treated by the window's view. */
export interface DrawnReference {
    number: number;
    name: string;
    x: number[];
    y: number[];
    percent: boolean;
}

const REFERENCE_WIDTH = 1.75;
const LABEL_FONT_SIZE = 11;
const LABEL_SHIFT = 4;

/**
 * `figure` with one trace per reference appended after the Selection's, in
 * `ink` and its own dash (`referenceDash`), unlifted under Offset. Small
 * multiples repeat every reference on each panel's axes. Reference traces
 * carry `meta.reference` and no live legend entry; stacked layouts get an
 * end label `R<n>` each. `figure.order` is left as it is: it lists the
 * Selection's traces only.
 */
export function withReferences(
    figure: Figure,
    input: FigureInput,
    references: readonly DrawnReference[],
    layout: "overlay" | "offset" | "multiples",
    labels: { group: string; hover: (number: number, name: string) => string },
): Figure {
    if (references.length === 0) return figure;
    const selection = figure.data.slice(0, figure.order.length);
    const panels: { xaxis?: string; yaxis?: string }[] = [];
    for (const trace of selection) {
        const known = panels.some(
            (panel) =>
                panel.xaxis === trace.xaxis && panel.yaxis === trace.yaxis,
        );
        if (!known) panels.push({ xaxis: trace.xaxis, yaxis: trace.yaxis });
    }
    if (panels.length === 0) panels.push({});
    const mode = hoverModeFor(visibleCurveCount(input.states));
    const log =
        (figure.layout.yaxis as { type?: string } | undefined)?.type === "log";
    const traces: Trace[] = [];
    for (const reference of references) {
        const label = labels.hover(reference.number, reference.name);
        const line =
            mode === "closest"
                ? closestHoverLine(
                      label,
                      "y",
                      input.titles.x,
                      layout === "offset" ? "" : input.titles.y,
                  )
                : unifiedHoverLine(label, "y");
        for (const panel of layout === "multiples" ? panels : [{}]) {
            traces.push({
                type: "scatter",
                mode: "lines",
                x: reference.x,
                y: reference.y,
                name: escapePlotlyText(
                    `R${reference.number} · ${reference.name}`,
                ),
                hovertemplate: `${line}<extra></extra>`,
                meta: { reference: reference.number },
                showlegend: false,
                // Plotly takes a dash length list (« 10px,3px,2px,3px »); its types list only the named dashes.
                line: {
                    color: input.theme.ink,
                    width: REFERENCE_WIDTH,
                    dash: referenceDash(reference.number),
                } as PlotData["line"],
                ...panel,
            });
        }
    }
    const notes =
        layout === "multiples"
            ? []
            : references.flatMap((reference) => {
                  const point = endPoint(
                      reference.x,
                      reference.y,
                      input.xReversed,
                  );
                  if (!point) return [];
                  const y = log ? annotationLogY(point.y) : point.y;
                  if (y === null || y === undefined) return [];
                  return [
                      {
                          x: point.x,
                          y,
                          text: `R${reference.number}`,
                          showarrow: false,
                          xanchor: "left",
                          yanchor: "middle",
                          xshift: LABEL_SHIFT,
                          font: {
                              family: input.theme.fontMono,
                              size: LABEL_FONT_SIZE,
                              color: input.theme.ink,
                          },
                      },
                  ];
              });
    return {
        ...figure,
        data: [...figure.data, ...traces],
        layout: {
            ...figure.layout,
            annotations: [
                ...((figure.layout.annotations ?? []) as unknown[]),
                ...notes,
            ],
        } as Partial<Layout>,
        follows: [...figure.follows, ...notes.map(() => [])],
        shown: [...figure.shown, ...notes.map(() => ({ on: 1, off: 1 }))],
    };
}
