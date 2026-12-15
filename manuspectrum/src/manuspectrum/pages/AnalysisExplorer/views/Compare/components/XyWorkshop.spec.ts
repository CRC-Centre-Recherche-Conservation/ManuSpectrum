import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed, h, ref, shallowRef } from "vue";

import CompareWindow from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/components/CompareWindow.vue";
import XyWorkshop from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/components/XyWorkshop.vue";

import { forgetPayloads } from "@/manuspectrum/pages/AnalysisExplorer/api/http.ts";
import {
    ANNOUNCE_KEY,
    LINKED_SELECTION_KEY,
    WINDOW_RESIZE_KEY,
} from "@/manuspectrum/pages/AnalysisExplorer/injection-keys.ts";
import { useExplorerStore } from "@/manuspectrum/pages/AnalysisExplorer/store/explorer.ts";
import {
    analysisHit,
    fileEntry,
    label,
    uuid,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/fixtures.ts";
import {
    emitPlotly,
    loadPlotly,
    plotly,
    resetPlotly,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/plotly.ts";
import { jsonResponse } from "@/manuspectrum/pages/AnalysisExplorer/testing/responses.ts";
import { OPEN_POPUP } from "@/manuspectrum/pages/AnalysisExplorer/composables/useLinkedSelection.ts";
import { reloadXrfSettings } from "@/manuspectrum/pages/AnalysisExplorer/composables/useXrfSettings.ts";
import {
    analysisNode,
    canvasNode,
    elementNode,
    fileNode,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/linked/node-id.ts";
import {
    clearLocalReferences,
    referenceFiles,
    useLocalReferences,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";
import { installDialog } from "@/manuspectrum/pages/AnalysisExplorer/testing/dialog.ts";
import { loadLineTable } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/xrf/line-table.ts";
import { writeXrfSettings } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/layout.ts";
import {
    logTickUpdate,
    panelWidths,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop-figure.ts";

import type { Reading } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import type { DOMWrapper, VueWrapper } from "@vue/test-utils";
import type {
    FileViewer,
    Series,
} from "@/manuspectrum/pages/AnalysisExplorer/api/types.ts";
import type { LinkedSelection } from "@/manuspectrum/pages/AnalysisExplorer/composables/useLinkedSelection.ts";
import type { NodeId } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/linked/node-id.ts";
import type { RelationLevel } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/linked/related.ts";
import type { FileLine } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/windows.ts";
import type { Figure } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop-figure.ts";

vi.mock("@/manuspectrum/pages/AnalysisExplorer/xy/plotly.ts", async () =>
    (
        await import("@/manuspectrum/pages/AnalysisExplorer/testing/plotly.ts")
    ).plotlyModule(),
);

interface TraceCall {
    name: string;
    x: number[];
    y: number[];
    customdata?: number[];
    xaxis?: string;
    mode: string;
    marker?: unknown;
    opacity: number;
    showlegend?: boolean;
    hovertemplate: string;
    line: { color: string; dash: string; width: number };
    legendrank: number;
}

interface LayoutCall {
    showlegend: boolean;
    paper_bgcolor: string;
    grid?: { rows: number; columns: number };
    annotations: { text: string; x: number; y: number; opacity: number }[];
    title?: { text: string; subtitle: { text: string } };
    xaxis: { title: { text: string }; autorange: unknown };
    yaxis: { title: { text: string }; showticklabels?: boolean };
    [axis: string]: unknown;
}

interface FakeLinked {
    linked: LinkedSelection;
    selection: { value: NodeId[] };
    slots: { value: (NodeId | null)[] };
    nodes: { value: Set<NodeId> };
    levels: { value: Map<NodeId, RelationLevel> };
    previewLevels: { value: Map<NodeId, RelationLevel> };
    toggle: ReturnType<typeof vi.fn>;
    preview: ReturnType<typeof vi.fn>;
}

const INK = "#1a1a2e";
const CONTEXT = "#8a8999";
const BACKGROUND = "#faf9f7";
const COLOURS = [
    "#1d4ed8",
    "#b45309",
    "#6d28d9",
    "#047857",
    "#b91c1c",
    "#0891b2",
    "#a16207",
    "#be185d",
    "#d42515",
    "#008016",
    "#7e58eb",
    "#d251b9",
];

function series(x: number[], y: number[], xReversed = false): Series {
    return {
        x,
        y,
        n_source: x.length,
        decimated: false,
        x_reversed: xReversed,
    };
}

const SERIES = series([1, 2, 3], [10, 30, 20]);

function curve(
    slot: number,
    n: number,
    viewer: Partial<FileViewer> = {},
): FileLine {
    const analysis = analysisHit(slot + 1);
    const file = fileEntry({
        id: uuid(700 + n),
        name: `S${n}.csv`,
        previewUrl: `http://testserver/api/spectrum-preview/${uuid(700 + n)}`,
        viewer: { ...fileEntry().viewer, ...viewer },
    });
    return { key: `an:${analysis.id}:-`, slot, analysis, file };
}

/** The eye's curve id (`XyLegend`'s `LegendEntry.id`) of the curve `curve(slot, n)` builds. */
function curveId(slot: number, n: number): string {
    return `an:${analysisHit(slot + 1).id}:-|${uuid(700 + n)}`;
}

function eyeButton(view: VueWrapper, id: string): DOMWrapper<Element> {
    return view.find(`[data-action="eye"][data-curve="${id}"]`);
}

const FOLIO_CANVAS = "https://iiif.example/f12r";

/** The part of Compare's linked selection the workshop reads, its state set by each spec. */
function fakeLinked(): FakeLinked {
    const selection = ref<NodeId[]>([]);
    const slots = ref<(NodeId | null)[]>([]);
    const nodes = ref(new Set<NodeId>());
    const levels = shallowRef(new Map<NodeId, RelationLevel>());
    const previewLevels = shallowRef(new Map<NodeId, RelationLevel>());
    const toggle = vi.fn();
    const preview = vi.fn();
    const linked = {
        selection: computed(() => selection.value),
        slots: computed(() => slots.value),
        graph: computed(() => ({
            symbols: new Map<string, string>(),
            nodes: nodes.value,
        })),
        levels: computed(() => levels.value),
        relations: computed(
            () =>
                new Map(
                    [...levels.value].map(([id, level]) => [
                        id,
                        { best: level, slots: [{ slot: 1, level }] },
                    ]),
                ),
        ),
        previewing: ref(null),
        previewSlot: computed(() => null),
        nextSlot: computed(() => 1),
        cue: shallowRef({ generation: 0, nodes: new Set() }),
        previewLevels: computed(() => previewLevels.value),
        labelOf: (id: NodeId) =>
            id === canvasNode(FOLIO_CANVAS)
                ? { value: "f. 12r", lang: "" }
                : null,
        toggle,
        preview,
    } as unknown as LinkedSelection;
    return {
        linked,
        selection,
        slots,
        nodes,
        levels,
        previewLevels,
        toggle,
        preview,
    };
}

/** The animation frames requested and not yet run; `nextFrame()` runs them. */
let frames: Map<number, FrameRequestCallback> = new Map();
let frameId = 0;

/** Replaces the timed animation frames with ones the spec runs, so no restyle depends on timing. */
function controlFrames(): void {
    frames = new Map();
    frameId = 0;
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
        frameId += 1;
        frames.set(frameId, callback);
        return frameId;
    });
    vi.stubGlobal("cancelAnimationFrame", (id: number) => {
        frames.delete(id);
    });
}

/** Runs every frame requested once pending updates have settled, then the work they started. */
async function nextFrame(): Promise<void> {
    await flushPromises();
    const due = [...frames.values()];
    frames.clear();
    due.forEach((callback) => callback(0));
    await flushPromises();
}

let fake: FakeLinked;
let fetchMock: ReturnType<typeof vi.fn>;
let wrapper: VueWrapper | null = null;
let answers: Map<string, Response>;
const announce = vi.fn();

/** Answers each preview by its file number `n`; the others get `SERIES`. */
function answer(n: number, response: Response): void {
    answers.set(`/api/spectrum-preview/${uuid(700 + n)}?n=full`, response);
}

const WINDOW_ID = "auto:xy:test";

async function mountWorkshop(
    curves: FileLine[],
    resize = ref(0),
    windowId = WINDOW_ID,
): Promise<VueWrapper> {
    wrapper = mount(CompareWindow, {
        attachTo: document.body,
        props: { title: "XRF", position: 1, total: 1, size: "M", folded: null },
        slots: { default: () => h(XyWorkshop, { curves, windowId }) },
        global: {
            provide: {
                [WINDOW_RESIZE_KEY as symbol]: resize,
                [LINKED_SELECTION_KEY as symbol]: fake.linked,
                [ANNOUNCE_KEY as symbol]: announce,
            },
        },
    });
    await flushPromises();
    return wrapper;
}

function lastDrawing(): { traces: TraceCall[]; layout: LayoutCall } {
    const call = plotly.react.mock.calls.at(-1);
    if (!call) throw new Error("Plotly.react was not called");
    return { traces: call[1] as TraceCall[], layout: call[2] as LayoutCall };
}

function readBlob(blob: Blob): Promise<string> {
    return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.readAsText(blob);
    });
}

function readBytes(blob: Blob): Promise<ArrayBuffer> {
    return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.readAsArrayBuffer(blob);
    });
}

function notes(view: VueWrapper): string[] {
    return view.findAll(".notes li").map((item) => item.text());
}

beforeEach(() => {
    forgetPayloads();
    resetPlotly();
    setActivePinia(createPinia());
    COLOURS.forEach((colour, index) =>
        document.documentElement.style.setProperty(
            `--series-${index + 1}`,
            colour,
        ),
    );
    document.documentElement.style.setProperty("--ink", INK);
    document.documentElement.style.setProperty("--series-context", CONTEXT);
    fake = fakeLinked();
    document.documentElement.style.setProperty("--bg", BACKGROUND);
    answers = new Map();
    fetchMock = vi.fn(
        async (url: string) => answers.get(url) ?? jsonResponse(SERIES),
    );
    vi.stubGlobal("fetch", fetchMock);
    controlFrames();
});

afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    announce.mockClear();
    clearLocalReferences();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.documentElement.removeAttribute("style");
});

describe("XyWorkshop", () => {
    it("asks every point of each readable file", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
            `/api/spectrum-preview/${uuid(701)}?n=full`,
            `/api/spectrum-preview/${uuid(702)}?n=full`,
        ]);
    });

    it("draws each curve in the hue of its order in the window, solid, named « A1 · file »", async () => {
        await mountWorkshop([curve(0, 1), curve(0, 2), curve(1, 3)]);
        const { traces, layout } = lastDrawing();
        expect(traces.map((trace) => trace.name)).toEqual([
            "A1 · S1.csv",
            "A1 · S2.csv",
            "A2 · S3.csv",
        ]);
        expect(traces.map((trace) => trace.line.color)).toEqual([
            COLOURS[0],
            COLOURS[1],
            COLOURS[2],
        ]);
        expect(traces.map((trace) => trace.line.dash)).toEqual([
            "solid",
            "solid",
            "solid",
        ]);
        expect(layout.showlegend).toBe(false);
        expect(layout.xaxis.title.text).toBe("Energy (keV)");
        expect(layout.yaxis.title.text).toBe("Counts");
    });

    it("draws lines only, every curve in colour — never grey or a fallback ink — the first file of each slot labelled at its end", async () => {
        await mountWorkshop([
            curve(0, 1),
            curve(0, 2),
            curve(1, 3),
            curve(9, 4),
        ]);
        const { traces, layout } = lastDrawing();
        // Identity trace order now: no curve is drawn under another any more.
        expect(traces.map((trace) => trace.name)).toEqual([
            "A1 · S1.csv",
            "A1 · S2.csv",
            "A2 · S3.csv",
            "A10 · S4.csv",
        ]);
        expect(traces.map((trace) => trace.mode)).toEqual(
            Array(4).fill("lines"),
        );
        expect(traces.every((trace) => trace.marker === undefined)).toBe(true);
        expect(traces.map((trace) => trace.line.color)).toEqual([
            COLOURS[0],
            COLOURS[1],
            COLOURS[2],
            COLOURS[3],
        ]);
        expect(traces.map((trace) => trace.line.width)).toEqual([
            1.5, 1.5, 1.5, 1.5,
        ]);
        expect(traces.map((trace) => trace.opacity)).toEqual([1, 1, 1, 1]);
        expect(traces[0].hovertemplate).toBe(
            "A1 · S1.csv · %{y:.4~g}<extra></extra>",
        );
        expect(traces.map((trace) => trace.legendrank)).toEqual([0, 0, 1, 9]);
        expect(layout.annotations.map((note) => note.text)).toEqual([
            `<span style="color:${COLOURS[0]}">━</span> A1`,
            `<span style="color:${COLOURS[2]}">━</span> A2`,
            `<span style="color:${COLOURS[3]}">━</span> A10`,
        ]);
        expect(layout.annotations[0]).toMatchObject({ x: 3, y: 20 });
    });

    it("labels a curve on a reversed X axis at its smallest X, its visual end", async () => {
        answer(1, jsonResponse(series([3, 2, 1], [5, 6, 7], true)));
        await mountWorkshop([curve(0, 1)]);
        expect(lastDrawing().layout.annotations[0]).toMatchObject({
            x: 1,
            y: 7,
        });
    });

    it("opens on overlay under nine curves regardless of which slots they are, multiples above", async () => {
        // Every curve takes its own hue now, so no slot special-cases the layout any more.
        await mountWorkshop([curve(8, 1), curve(9, 2)]);
        expect(lastDrawing().layout.grid).toBeUndefined();
    });

    it("titles the axes from the first drawn spectrum that stores a title", async () => {
        await mountWorkshop([
            curve(0, 1, { xLabel: null, yLabel: null }),
            curve(1, 2, { xLabel: "Energy (eV)", yLabel: "Net counts" }),
        ]);
        const { layout } = lastDrawing();
        expect(layout.xaxis.title.text).toBe("Energy (eV)");
        expect(layout.yaxis.title.text).toBe("Net counts");
    });

    it("skips a stored title that holds only spaces", async () => {
        await mountWorkshop([
            curve(0, 1, { xLabel: " ", yLabel: "  " }),
            curve(1, 2, { xLabel: "Energy (eV) ", yLabel: "Net counts" }),
        ]);
        const { layout } = lastDrawing();
        expect(layout.xaxis.title.text).toBe("Energy (eV)");
        expect(layout.yaxis.title.text).toBe("Net counts");
    });

    it("names a file too large to draw in full and one with nothing to draw, and draws the others", async () => {
        answer(1, jsonResponse({}, 413));
        answer(2, {
            ok: true,
            status: 204,
            json: async () => ({}),
        } as Response);
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(2, 3),
        ]);
        expect(lastDrawing().traces.map((trace) => trace.name)).toEqual([
            "A3 · S3.csv",
        ]);
        expect(notes(view)).toEqual([
            "A1 · S1.csv: too large to draw in full; download the file to read it.",
            "A2 · S2.csv: nothing to draw.",
        ]);
        expect(view.find(".retry").exists()).toBe(false);
    });

    it("folds the files with nothing to draw into one disclosure line that names them", async () => {
        const nothing = {
            ok: true,
            status: 204,
            json: async () => ({}),
        } as Response;
        answer(1, jsonResponse({}, 413));
        answer(2, nothing);
        answer(3, nothing);
        answer(4, nothing);
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(1, 3),
            curve(2, 4),
            curve(2, 5),
        ]);
        expect(notes(view)).toEqual([
            "A1 · S1.csv: too large to draw in full; download the file to read it.",
        ]);
        const folded = view.find("details.empty-files");
        expect(folded.find("summary").text()).toBe(
            "3 files with nothing to draw",
        );
        expect(folded.findAll("li").map((item) => item.text())).toEqual([
            "A2 · S2.csv",
            "A2 · S3.csv",
            "A3 · S4.csv",
        ]);
        expect(lastDrawing().traces.map((trace) => trace.name)).toEqual([
            "A3 · S5.csv",
        ]);
    });

    it("keeps a single file with nothing to draw as a plain note", async () => {
        answer(1, {
            ok: true,
            status: 204,
            json: async () => ({}),
        } as Response);
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(view.find("details.empty-files").exists()).toBe(false);
        expect(notes(view)).toEqual(["A1 · S1.csv: nothing to draw."]);
    });

    it("keeps a curve's colour when an earlier file of the window failed to load", async () => {
        answer(1, jsonResponse({}, 503));
        await mountWorkshop([curve(0, 1), curve(0, 2)]);
        const { traces } = lastDrawing();
        expect(traces.map((trace) => trace.name)).toEqual(["A1 · S2.csv"]);
        expect(traces[0].line.color).toBe(COLOURS[1]);
        expect(traces[0].line.dash).toBe("solid");
    });

    it("says a file missing from the server is not found, without a retry", async () => {
        answer(1, jsonResponse({}, 410));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(notes(view)).toEqual([
            "A1 · S1.csv: file not found on the server.",
        ]);
        expect(view.find(".retry").exists()).toBe(false);
    });

    it("offers a retry when a file fails on a server error", async () => {
        answer(1, jsonResponse({}, 503));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(notes(view)).toEqual(["A1 · S1.csv could not be drawn."]);
        answers.clear();
        await view.find(".retry").trigger("click");
        await flushPromises();
        expect(lastDrawing().traces).toHaveLength(2);
    });

    it("lifts each offset curve by a step, keeping the real values for the hover, without Y tick labels", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await view.find('[data-layout="offset"]').trigger("click");
        await flushPromises();
        const { traces, layout } = lastDrawing();
        expect(traces[0].y).toEqual([10, 30, 20]);
        expect(traces[1].y).toEqual([32, 52, 42]);
        expect(traces[1].customdata).toEqual([10, 30, 20]);
        expect(traces[1].hovertemplate).toBe(
            "A2 · %{customdata:.4~g}<extra></extra>",
        );
        expect(layout.yaxis.title.text).toBe("Counts (offset)");
        expect(layout.yaxis.showticklabels).toBe(false);
        expect(
            view.find('[data-layout="offset"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("lifts an offset curve above the whole curve below it, whatever their ranges", async () => {
        answer(1, jsonResponse(series([1, 2, 3], [100, 120, 110])));
        answer(3, jsonResponse(series([1, 2, 3], [-5, 0, 5])));
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(2, 3),
        ]);
        await view.find('[data-layout="offset"]').trigger("click");
        await flushPromises();
        const { traces } = lastDrawing();
        for (let index = 1; index < traces.length; index += 1) {
            expect(Math.min(...traces[index].y)).toBeGreaterThan(
                Math.max(...traces[index - 1].y),
            );
        }
        expect(traces[2].customdata).toEqual([-5, 0, 5]);
    });

    it("opens on small multiples above eight curves, one panel per slot zoomed together along X, and goes back to overlay", async () => {
        const curves = Array.from({ length: 9 }, (_, index) =>
            curve(index, index + 1),
        );
        const view = await mountWorkshop(curves);
        const { traces, layout } = lastDrawing();
        expect(layout.grid).toMatchObject({ rows: 3, columns: 3 });
        // Identity trace/panel order: no curve is drawn under another any more.
        expect(traces.map((trace) => trace.xaxis)).toEqual([
            "x",
            "x2",
            "x3",
            "x4",
            "x5",
            "x6",
            "x7",
            "x8",
            "x9",
        ]);
        expect(layout.xaxis2).toMatchObject({ matches: "x" });
        expect(layout.xaxis).not.toHaveProperty("matches");
        const texts = layout.annotations.map((note) => note.text);
        curves.forEach((_, index) =>
            expect(texts[index]).toContain(
                `A${index + 1} · MS${index + 1}_f12_XRF_03`,
            ),
        );
        expect(texts.slice(9)).toEqual(["Energy (keV)", "Counts"]);
        // Every panel is its own hue, the 9th (window position 8) included.
        expect(traces[8].line.color).toBe(COLOURS[8]);

        await view.find('[data-layout="overlay"]').trigger("click");
        await flushPromises();
        const overlay = lastDrawing();
        expect(overlay.layout.grid).toBeUndefined();
        // Every curve is its own hue now: all nine get an end label, A9 included.
        expect(overlay.layout.annotations).toHaveLength(9);
        expect(
            overlay.layout.annotations.some((note) => note.text.endsWith("A9")),
        ).toBe(true);
    });

    it("overlays eight curves", async () => {
        await mountWorkshop(
            Array.from({ length: 8 }, (_, index) => curve(index, index + 1)),
        );
        expect(lastDrawing().layout.grid).toBeUndefined();
    });

    it("offers the treatments of the preset, and runs the chosen one on every curve, named in the Y title", async () => {
        answer(2, jsonResponse(series([1, 2, 3], [-40, 20, 10])));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const options = view.findAll("select option");
        expect(options.map((option) => option.attributes("value"))).toEqual([
            "base",
            "normalize-max",
        ]);
        expect(options.map((option) => option.text())).toEqual([
            "As measured",
            "Normalised to maximum",
        ]);
        await view.find("select").setValue("normalize-max");
        await flushPromises();
        const { traces, layout } = lastDrawing();
        expect(traces[0].y).toEqual([1 / 3, 1, 2 / 3]);
        expect(traces[1].y).toEqual([-1, 0.5, 0.25]);
        expect(layout.yaxis.title.text).toBe("Counts [normalised to maximum]");
    });

    it("names a treatment in the Y title with the words of its menu entry", async () => {
        const view = await mountWorkshop([
            curve(0, 1, { presetKey: "mass_spec" }),
        ]);
        const option = view.find('select option[value="normalize-area"]');
        expect(option.text()).toBe("Normalised to total (TIC)");
        await view.find("select").setValue("normalize-area");
        await flushPromises();
        expect(lastDrawing().layout.yaxis.title.text).toBe(
            "Counts [normalised to total (TIC)]",
        );
    });

    it("offers only the treatments shared by different presets, and says so", async () => {
        const view = await mountWorkshop([
            curve(0, 1, { presetKey: "fors" }),
            curve(1, 2, { presetKey: "ftir_reflection" }),
        ]);
        expect(
            view
                .findAll("select option")
                .map((option) => option.attributes("value")),
        ).toEqual(["base", "log-inverse-r", "kubelka-munk"]);
        expect(view.find(".mixed").text()).toBe(
            "These spectra come from different configurations: only the treatments they share are offered.",
        );
    });

    it("shows no different-configurations note for presets that offer the same treatments", async () => {
        const view = await mountWorkshop([
            curve(0, 1, { presetKey: "fors" }),
            curve(1, 2, { presetKey: "fors_reflectance" }),
        ]);
        expect(view.find(".mixed").exists()).toBe(false);
    });

    const COMPUTED_SENTENCE =
        "Data calibrated by ManuSpectrum: reflectance R = (S − D) / (W − D), the sample signal (S) corrected for the dark signal (D, 0 when the file gives none) and referenced to the white standard (W).";
    const SUPPLIED_SENTENCE =
        "Values as deposited in the file, not processed by ManuSpectrum.";

    function tag(view: VueWrapper) {
        return view.find(".toolbar .processing-tag");
    }

    function tipText(view: VueWrapper): string {
        return view.find(".toolbar .processing-tip [role=tooltip]").text();
    }

    it("labels the window « Calibrated data » when every drawn file is computed, the sentence in its tip", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "computed" }));
        const view = await mountWorkshop([curve(0, 1)]);
        expect(tag(view).text()).toBe("Calibrated data");
        expect(tipText(view)).toBe(COMPUTED_SENTENCE);
        expect(view.find(".note.processing").exists()).toBe(false);
    });

    it("labels the window « As deposited » when every drawn file is supplied", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "supplied" }));
        const view = await mountWorkshop([curve(0, 1)]);
        expect(tag(view).text()).toBe("As deposited");
        expect(tipText(view)).toBe(SUPPLIED_SENTENCE);
    });

    it("makes the label a keyboard-reachable button described by its tip", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "computed" }));
        const view = await mountWorkshop([curve(0, 1)]);
        const button = tag(view);
        expect(button.element.tagName).toBe("BUTTON");
        const tip = view.find(".processing-tip [role=tooltip]");
        expect(button.attributes("aria-describedby")).toBe(
            tip.attributes("id"),
        );
    });

    it("warns for a file whose white reference column is missing, the warning staying a visible line", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "mismatch" }));
        const view = await mountWorkshop([curve(0, 1)]);
        expect(tag(view).text()).toBe("As deposited");
        expect(tipText(view)).toBe(SUPPLIED_SENTENCE);
        expect(view.find(".mismatch").text()).toBe(
            "A1 · S1.csv: Values as deposited in the file. The configuration expects a white standard column this file does not hold.",
        );
    });

    it("reads each curve's own processing when a file before it has nothing to draw", async () => {
        answer(1, {
            ok: true,
            status: 204,
            json: async () => ({}),
        } as Response);
        answer(2, jsonResponse({ ...SERIES, processing: "mismatch" }));
        answer(3, jsonResponse({ ...SERIES, processing: "supplied" }));
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(2, 3),
        ]);
        expect(tag(view).text()).toBe("As deposited");
        expect(tipText(view)).toBe(SUPPLIED_SENTENCE);
        expect(view.findAll(".mismatch")).toHaveLength(1);
        expect(view.find(".mismatch").text()).toContain(
            "A2 · S2.csv: Values as deposited",
        );
    });

    it("labels a window « Mixed data » and names the files of each kind in the tip", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "supplied" }));
        answer(2, jsonResponse({ ...SERIES, processing: "computed" }));
        answer(3, jsonResponse({ ...SERIES, processing: "mismatch" }));
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(2, 3),
        ]);
        expect(tag(view).text()).toBe("Mixed data");
        expect(tipText(view)).toBe(
            `A2 · S2.csv — ${COMPUTED_SENTENCE} A1 · S1.csv — ${SUPPLIED_SENTENCE}`,
        );
        expect(view.findAll(".mismatch")).toHaveLength(1);
    });

    it("puts the label on the toolbar and the warning above the plot, with no notes list", async () => {
        answer(1, jsonResponse({ ...SERIES, processing: "supplied" }));
        answer(2, jsonResponse({ ...SERIES, processing: "mismatch" }));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const plot = view.find(".plot-area").element;
        expect(view.find(".toolbar").element.contains(tag(view).element)).toBe(
            true,
        );
        expect(
            view.find(".mismatch").element.compareDocumentPosition(plot) &
                Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
        expect(view.find("ul.notes").exists()).toBe(false);
    });

    it("shows no label for a file whose answer carries no processing", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        expect(view.find(".processing-tag").exists()).toBe(false);
        expect(view.find(".processing-tip").exists()).toBe(false);
    });

    it("offers no treatment menu for a preset without views", async () => {
        const view = await mountWorkshop([curve(0, 1, { presetKey: null })]);
        expect(view.find("select").exists()).toBe(false);
        expect(view.find(".mixed").exists()).toBe(false);
    });

    it("flags a curve out of the shared X range", async () => {
        answer(3, jsonResponse(series([100, 200], [1, 2])));
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(2, 3),
        ]);
        expect(notes(view)).toEqual([
            "A3 · S3.csv: out of the shared X range.",
        ]);
        await view.find('[data-action="table"]').trigger("click");
        expect(view.findAll(".xy-curve-list .flag")).toHaveLength(1);
    });

    it("keeps a reversed X axis reversed on reset", async () => {
        answers.set(
            `/api/spectrum-preview/${uuid(701)}?n=full`,
            jsonResponse(series([3, 2, 1], [1, 2, 3], true)),
        );
        const view = await mountWorkshop([curve(0, 1)]);
        expect(lastDrawing().layout.xaxis.autorange).toBe("reversed");
        emitPlotly(view.find(".chart").element, "plotly_relayout", {
            "xaxis.range[0]": 3,
            "xaxis.range[1]": 2,
        });
        await flushPromises();
        await view.find('[data-action="reset"]').trigger("click");
        await flushPromises();
        expect(plotly.relayout).toHaveBeenCalledWith(expect.any(HTMLElement), {
            "xaxis.autorange": "reversed",
            "yaxis.autorange": true,
        });
    });

    it("exports the PNG on the page background, with Plotly's legend, a title and a source line, a hidden curve out of the legend", async () => {
        const click = vi
            .spyOn(HTMLAnchorElement.prototype, "click")
            .mockImplementation(() => undefined);
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await nextFrame();
        await flushPromises();
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const [figure, options] = plotly.toImage.mock.calls[0] as [
            { data: TraceCall[]; layout: LayoutCall },
            { format: string },
        ];
        expect(figure.layout.paper_bgcolor).toBe(BACKGROUND);
        expect(figure.layout.plot_bgcolor).toBe(BACKGROUND);
        expect(figure.layout.showlegend).toBe(true);
        expect(figure.layout.title?.text).toBe("Counts against Energy (keV)");
        expect(figure.layout.title?.subtitle.text).toMatch(
            /^Source: ManuSpectrum, http:\/\/localhost/,
        );
        expect(figure.data.map((trace) => trace.showlegend)).toEqual([
            true,
            false,
        ]);
        expect(options.format).toBe("png");
        expect(click).toHaveBeenCalledTimes(1);
    });

    it("says what the CSV holds in its button's tooltip and description", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        const button = view.find('[data-action="csv"]');
        const note =
            "The CSV holds the values drawn, treatment included and offset left out: two columns per curve.";
        expect(
            document.getElementById(button.attributes("aria-labelledby")!)
                ?.textContent,
        ).toBe("Download CSV");
        expect(
            document.getElementById(button.attributes("aria-describedby")!)
                ?.textContent,
        ).toBe(note);
        expect(
            button.element
                .closest(".help-tip")
                ?.querySelector('[role="tooltip"]')?.textContent,
        ).toContain(note);
    });

    it("puts its actions in its window's header: reset only once zoomed, PNG, CSV and the table as a toggle", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const actions = (): string[] =>
            view
                .findAll(".head .actions [data-action]")
                .map((button) => button.attributes("data-action")!);
        expect(actions()).toEqual(["png", "csv", "table"]);
        emitPlotly(view.find(".chart").element, "plotly_relayout", {
            "xaxis.range[0]": 1,
            "xaxis.range[1]": 2,
        });
        await flushPromises();
        expect(actions()).toEqual(["reset", "png", "csv", "table"]);
        emitPlotly(view.find(".chart").element, "plotly_relayout", {
            "annotations[0].opacity": 0.3,
        });
        await flushPromises();
        expect(actions()).toEqual(["reset", "png", "csv", "table"]);
        await view.find('[data-action="reset"]').trigger("click");
        await flushPromises();
        expect(actions()).toEqual(["png", "csv", "table"]);

        const table = view.find('[data-action="table"]');
        expect(table.attributes("aria-pressed")).toBe("false");
        await table.trigger("click");
        await flushPromises();
        expect(actions()).toEqual(["csv", "table"]);
        expect(
            view.find('[data-action="table"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("takes a press on a curve that slipped into a zoom box under 20 px for a click: the axes go back, the curve toggles", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const chart = view.find(".chart").element;
        Object.assign(chart, {
            _fullLayout: {
                xaxis: { range: [1, 3], autorange: true, _length: 400 },
                yaxis: { range: [10, 30], autorange: true, _length: 300 },
            },
        });
        const actions = (): string[] =>
            view
                .findAll(".head .actions [data-action]")
                .map((button) => button.attributes("data-action")!);
        emitPlotly(chart, "plotly_hover", {
            points: [{ curveNumber: 1, y: 30 }],
            event: { pointerType: "mouse" },
        });
        chart.dispatchEvent(new Event("pointerdown"));
        emitPlotly(chart, "plotly_unhover", { points: [], event: {} });
        plotly.relayout.mockClear();
        emitPlotly(chart, "plotly_relayout", {
            "xaxis.range[0]": 2,
            "xaxis.range[1]": 2.05,
            "yaxis.range[0]": 20,
            "yaxis.range[1]": 20.5,
        });
        await flushPromises();
        expect(plotly.relayout).toHaveBeenCalledWith(chart, {
            "xaxis.autorange": true,
            "yaxis.autorange": true,
        });
        expect(fake.toggle).toHaveBeenCalledWith(
            analysisNode(analysisHit(2).id),
        );
        expect(actions()).toEqual(["png", "csv", "table"]);

        plotly.relayout.mockClear();
        chart.dispatchEvent(new Event("pointerdown"));
        emitPlotly(chart, "plotly_relayout", {
            "xaxis.range[0]": 1.5,
            "xaxis.range[1]": 2.5,
        });
        await flushPromises();
        expect(plotly.relayout).not.toHaveBeenCalledWith(
            chart,
            expect.objectContaining({ "xaxis.autorange": true }),
        );
        expect(fake.toggle).toHaveBeenCalledTimes(1);
        expect(actions()).toEqual(["reset", "png", "csv", "table"]);
    });

    it("gives back the chart layout it left for the table", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await view.find('[data-layout="offset"]').trigger("click");
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(
            view
                .findAll(".layouts [aria-pressed='true']")
                .map((button) => button.attributes("data-layout")),
        ).toEqual([]);
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(
            view.find('[data-layout="offset"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("offers the chart layouts as icon toggles named by their tooltip", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const names = view
            .findAll(".layouts [data-layout]")
            .map(
                (button) =>
                    document.getElementById(
                        button.attributes("aria-labelledby")!,
                    )?.textContent,
            );
        expect(names).toEqual(["Overlay", "Offset", "Grid"]);
        expect(view.find('.layouts [data-layout="table"]').exists()).toBe(
            false,
        );
    });

    it("shows a selection by restyling the drawn chart once, style attributes only, hiding the curves it does not link", async () => {
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(9, 3),
        ]);
        plotly.react.mockClear();
        plotly.relayout.mockClear();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
            [fileNode(uuid(701)), "direct"],
        ]);
        await nextFrame();
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
        const [, update] = plotly.restyle.mock.calls[0] as [
            HTMLElement,
            Record<string, unknown[]>,
        ];
        expect(Object.keys(update).sort()).toEqual([
            "hoverinfo",
            "hovertemplate",
            "line.color",
            "line.dash",
            "line.width",
            "opacity",
        ]);
        // Identity order (no context-first sort any more): the linked curve
        // (index 0) is emphasised, the other two hidden — colour and dash
        // always stay each curve's own; the focus never changes them.
        expect(update.opacity).toEqual([1, 0, 0]);
        expect(update.hoverinfo).toEqual(["all", "skip", "skip"]);
        expect(update["line.width"]).toEqual([2.5, 1.5, 1.5]);
        expect(update["line.color"]).toEqual([
            COLOURS[0],
            COLOURS[1],
            COLOURS[2],
        ]);
        expect(update["line.dash"]).toEqual(["solid", "solid", "solid"]);
        expect(plotly.relayout).toHaveBeenCalledTimes(1);
        expect(plotly.relayout.mock.calls[0][1]).toEqual({
            "annotations[1].opacity": 0,
            "annotations[2].opacity": 0,
        });
        expect(view.findAll(".xy-legend .entry")).toHaveLength(3);
        expect(
            view
                .findAll(".xy-legend .entry.unrelated")
                .map((entry) => entry.find(".slot").text()),
        ).toEqual(["A2", "A10"]);

        fake.selection.value = [];
        fake.levels.value = new Map();
        await nextFrame();
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
        expect(plotly.restyle).toHaveBeenCalledTimes(2);
        expect(
            (plotly.restyle.mock.calls[1][1] as Record<string, unknown[]>)
                .opacity,
        ).toEqual([1, 1, 1]);
    });

    it("restyle never targets a trace beyond the Selection's", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2), curve(9, 3)]);
        plotly.react.mockClear();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
        expect(plotly.restyle.mock.calls[0][2]).toEqual([0, 1, 2]);
    });

    it("restyles nothing while a draw is in flight, and shows the new states once it ends", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await nextFrame();
        let finish: () => void = () => undefined;
        plotly.react.mockImplementationOnce(
            () =>
                new Promise<undefined>(
                    (resolve) => (finish = () => resolve(undefined)),
                ),
        );
        await view.find('.layouts [data-layout="offset"]').trigger("click");
        await flushPromises();
        expect(plotly.react).toHaveBeenCalledTimes(2);
        plotly.restyle.mockClear();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await nextFrame();
        expect(plotly.restyle).not.toHaveBeenCalled();
        finish();
        await flushPromises();
        await nextFrame();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
        expect(
            (plotly.restyle.mock.calls[0][1] as Record<string, unknown[]>)
                .opacity,
        ).toEqual([1, 0]);
    });

    it("restyles nothing once the drawn figure no longer holds the window's curves", async () => {
        const curves = ref([curve(0, 1), curve(1, 2)]);
        wrapper = mount(CompareWindow, {
            attachTo: document.body,
            props: {
                title: "XRF",
                position: 1,
                total: 1,
                size: "M",
                folded: null,
            },
            slots: {
                default: () =>
                    h(XyWorkshop, {
                        curves: curves.value,
                        windowId: WINDOW_ID,
                    }),
            },
            global: {
                provide: {
                    [WINDOW_RESIZE_KEY as symbol]: ref(0),
                    [LINKED_SELECTION_KEY as symbol]: fake.linked,
                },
            },
        });
        await flushPromises();
        await nextFrame();
        plotly.react.mockClear();
        plotly.restyle.mockClear();
        curves.value = [];
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await flushPromises();
        await nextFrame();
        expect(plotly.react).not.toHaveBeenCalled();
        expect(plotly.restyle).not.toHaveBeenCalled();
    });

    it("restyles nothing when the states are the ones already shown", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await nextFrame();
        expect(plotly.restyle).not.toHaveBeenCalled();
        fake.levels.value = new Map();
        await nextFrame();
        expect(plotly.restyle).not.toHaveBeenCalled();
    });

    it("restyles once however many state changes come before the frame", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await nextFrame();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await flushPromises();
        fake.selection.value = [analysisNode(analysisHit(2).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(2).id), "self"],
        ]);
        await flushPromises();
        await nextFrame();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
    });

    it("draws outside Compare: no linked selection, no window id, an own title for the PNG", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        wrapper = mount(XyWorkshop, {
            attachTo: document.body,
            props: { curves: [curve(0, 1), curve(1, 2)], title: "Own title" },
        });
        await flushPromises();
        await nextFrame();
        expect(plotly.react).toHaveBeenCalled();
        expect(plotly.restyle).not.toHaveBeenCalled();
    });

    it("shows an empty window without drawing it", async () => {
        const view = await mountWorkshop([]);
        await nextFrame();
        expect(plotly.react).not.toHaveBeenCalled();
        expect(view.find(".chart").exists()).toBe(false);
    });

    it("keeps a curve unlinked when the selection links only other nodes", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await nextFrame();
        fake.selection.value = [canvasNode(FOLIO_CANVAS)];
        fake.levels.value = new Map([[canvasNode(FOLIO_CANVAS), "direct"]]);
        await nextFrame();
        const update = plotly.restyle.mock.calls.at(-1)?.[1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity).toEqual([0, 0]);
    });

    it("follows a resize without redrawing while the table is shown", async () => {
        const resize = ref(0);
        const view = await mountWorkshop([curve(0, 1)], resize);
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        plotly.react.mockClear();
        resize.value += 1;
        await nextFrame();
        expect(plotly.react).not.toHaveBeenCalled();
    });

    it("says nothing of a PNG that Plotly could not make", async () => {
        const error = vi.spyOn(console, "error").mockImplementation(() => {});
        const click = vi
            .spyOn(HTMLAnchorElement.prototype, "click")
            .mockImplementation(() => undefined);
        const view = await mountWorkshop([curve(0, 1)]);
        plotly.toImage.mockRejectedValueOnce(new Error("no image"));
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        expect(error).toHaveBeenCalled();
        expect(click).not.toHaveBeenCalled();
    });

    it("ends quietly when the chart fails to draw after its window is gone", async () => {
        const error = vi.spyOn(console, "error").mockImplementation(() => {});
        let fail: (reason: Error) => void = () => undefined;
        plotly.react.mockImplementationOnce(
            () => new Promise<undefined>((_resolve, reject) => (fail = reject)),
        );
        const view = await mountWorkshop([curve(0, 1)]);
        view.unmount();
        wrapper = null;
        fail(new Error("late"));
        await flushPromises();
        expect(error).not.toHaveBeenCalled();
    });

    it("restyles again to states it failed to show", async () => {
        const error = vi.spyOn(console, "error").mockImplementation(() => {});
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        plotly.restyle.mockRejectedValueOnce(new Error("restyle failed"));
        const linkedLevels = (): Map<NodeId, RelationLevel> =>
            new Map([[analysisNode(analysisHit(1).id), "self"]]);
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = linkedLevels();
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
        expect(error).toHaveBeenCalled();

        fake.levels.value = linkedLevels();
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalledTimes(2);

        fake.levels.value = linkedLevels();
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalledTimes(2);
    });

    it("draws a legend swatch as the chart draws its curve: its window hue, never grey or a fallback ink", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(9, 2)]);
        const strokes = (): string[] =>
            view
                .findAll(".xy-legend .swatch line")
                .map((line) => (line.element as SVGLineElement).style.stroke);
        expect(strokes()).toEqual(["var(--series-1)", "var(--series-2)"]);
        // A link never recolours a curve, only thickens it: the swatch stays the curve's own hue.
        fake.selection.value = [analysisNode(analysisHit(10).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(10).id), "self"],
        ]);
        await flushPromises();
        expect(strokes()).toEqual(["var(--series-1)", "var(--series-2)"]);
    });

    it("says so when the selection links no curve of the window", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(view.find(".isolated").exists()).toBe(false);
        fake.selection.value = [analysisNode(analysisHit(7).id)];
        await flushPromises();
        expect(view.find(".isolated").text()).toBe(
            "No curve here is linked to the selection; press a legend entry to add it.",
        );
        expect(view.findAll(".xy-legend .entry")).toHaveLength(2);
    });

    it("says so when the legend's eye alone has hidden every curve", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await eyeButton(view, curveId(1, 2)).trigger("click");
        await flushPromises();
        expect(view.find(".isolated").text()).toBe(
            "Every curve is hidden; « Show all spectra » brings them back.",
        );
    });

    it("emphasises what a preview links, hidden by the selection or not", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        fake.previewLevels.value = new Map([[fileNode(uuid(702)), "self"]]);
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls.at(-1)?.[1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity).toEqual([1, 1]);
        expect(update["line.width"]).toEqual([2.5, 2.5]);
    });

    it("lists every curve in an HTML legend grouped by slot, a press toggling the analysis, or the file when the slot holds several", async () => {
        const view = await mountWorkshop([
            curve(0, 1),
            curve(0, 2),
            curve(1, 3),
        ]);
        const entries = view.findAll(".xy-legend .entry");
        expect(entries.map((entry) => entry.attributes("data-node"))).toEqual([
            analysisNode(analysisHit(1).id),
            fileNode(uuid(701)),
            fileNode(uuid(702)),
            analysisNode(analysisHit(2).id),
        ]);
        await entries[3].trigger("click");
        await entries[2].trigger("click");
        expect(fake.toggle.mock.calls).toEqual([
            [analysisNode(analysisHit(2).id)],
            [fileNode(uuid(702))],
        ]);
        fake.selection.value = [analysisNode(analysisHit(2).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(2).id), "self"],
        ]);
        await flushPromises();
        const pressed = view.findAll(".xy-legend .entry");
        expect(pressed[3].attributes("aria-pressed")).toBe("true");
        expect(pressed[3].attributes("data-rel")).toBe("self");
        expect(pressed[0].attributes("data-rel")).toBe("none");
        expect(pressed[0].find(".add").exists()).toBe(true);
        expect(
            document.getElementById(pressed[0].attributes("aria-describedby")!)
                ?.textContent,
        ).toBe("Not linked to the selection: press to add it.");
    });

    it("shows a slot's entry pinned only when its own node is, not when one of its files is", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(0, 2)]);
        fake.selection.value = [fileNode(uuid(701))];
        fake.levels.value = new Map([
            [fileNode(uuid(701)), "self"],
            [analysisNode(analysisHit(1).id), "direct"],
        ]);
        await flushPromises();
        expect(
            view
                .findAll(".xy-legend .entry")
                .map((entry) => [
                    entry.attributes("data-rel"),
                    entry.attributes("aria-pressed"),
                ]),
        ).toEqual([
            ["direct", "false"],
            ["self", "true"],
            ["direct", "false"],
        ]);
        expect(view.findAll(".xy-legend .entry.unrelated")).toHaveLength(0);
    });

    it("gives each slot's legend entry two lines: label, analysis and technique, then component, folio and its one file", async () => {
        const placed = curve(0, 1);
        placed.analysis = {
            ...placed.analysis,
            canvas: FOLIO_CANVAS,
            components: [
                {
                    id: uuid(951),
                    model: "component",
                    name: label("Border"),
                },
            ],
        };
        const bare = curve(1, 2);
        bare.analysis = { ...bare.analysis, technique: null };
        const view = await mountWorkshop([placed, bare, curve(1, 3)]);
        const [first, second] = view.findAll(
            ".xy-legend .group > .row > .entry",
        );
        expect(first.find(".id").text()).toBe("A1MS1_f12_XRF_03XRF");
        expect(first.find(".technique").text()).toBe("XRF");
        expect(first.find(".ctx .glyph").exists()).toBe(true);
        expect(first.find(".ctx .component").text()).toBe("Border");
        expect(first.find(".ctx .folio").text()).toBe("f. 12r");
        expect(first.find(".ctx .file").text()).toBe("S1.csv");
        expect(second.find(".technique").exists()).toBe(false);
        expect(second.find(".ctx").exists()).toBe(false);
    });

    it("joins every component a slot's analysis observes in its legend entry", async () => {
        const two = curve(2, 4);
        two.analysis = {
            ...two.analysis,
            components: [
                { id: uuid(951), model: "component", name: label("Border") },
                { id: uuid(952), model: "component", name: label("Initial") },
            ],
        };
        const both = await mountWorkshop([two]);
        expect(both.find(".ctx .component").text()).toBe("Border, Initial");
    });

    it("draws a window's only curve solid in the first hue even when its item is slot 21", async () => {
        const view = await mountWorkshop([curve(20, 1)]);
        const { traces, layout } = lastDrawing();
        expect(traces[0].line).toMatchObject({
            color: COLOURS[0],
            dash: "solid",
        });
        expect(
            (view.find(".xy-legend .swatch line").element as SVGLineElement)
                .style.stroke,
        ).toBe("var(--series-1)");
        expect(layout.annotations[0].text).toContain(`color:${COLOURS[0]}">━`);
    });

    it("draws the 13th curve of a window in the first hue, dashed, in its curve, its legend swatch and its end label", async () => {
        const view = await mountWorkshop(
            Array.from({ length: 13 }, (_, index) => curve(index, index + 1)),
        );
        const { traces, layout } = lastDrawing();
        expect(traces[12].line).toMatchObject({
            color: COLOURS[0],
            dash: "6px,2px",
        });
        expect(traces.slice(0, 12).map((trace) => trace.line.dash)).toEqual(
            Array(12).fill("solid"),
        );
        const swatches = view.findAll(".xy-legend .swatch line");
        expect((swatches[12].element as SVGLineElement).style.stroke).toBe(
            "var(--series-1)",
        );
        expect(layout.annotations[12].text).toContain("╍");
    });

    it("colours two windows independently", async () => {
        const first = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const one = lastDrawing().traces.map((trace) => trace.line.color);
        first.unmount();
        wrapper = null;
        plotly.react.mockClear();
        await mountWorkshop([curve(7, 3)], ref(0), "auto:xy:other");
        const two = lastDrawing().traces.map((trace) => trace.line.color);
        expect(one).toEqual([COLOURS[0], COLOURS[1]]);
        expect(two).toEqual([COLOURS[0]]);
    });

    it("gives the chart, the hover, the legend swatch and the end label the same colour for each curve", async () => {
        const view = await mountWorkshop([
            curve(5, 1),
            curve(2, 2),
            curve(2, 3),
        ]);
        const { traces, layout } = lastDrawing();
        const swatches = view
            .findAll(".xy-legend .swatch line")
            .map((line) => (line.element as SVGLineElement).style.stroke);
        expect(traces.map((trace) => trace.line.color)).toEqual([
            COLOURS[0],
            COLOURS[1],
            COLOURS[2],
        ]);
        // Plotly's hover box takes its swatch from the trace's own line colour.
        // The legend lists the slots in order (A3 with its two files, then A6).
        expect(new Set(swatches)).toEqual(
            new Set(["var(--series-1)", "var(--series-2)", "var(--series-3)"]),
        );
        expect(swatches[0]).toBe("var(--series-2)");
        expect(layout.annotations.map((note) => note.text)).toEqual([
            `<span style="color:${COLOURS[0]}">━</span> A6`,
            `<span style="color:${COLOURS[1]}">━</span> A3`,
        ]);
    });

    it("moves no colour when a file fails to load or another curve joins the window", async () => {
        answer(1, jsonResponse({}, 503));
        const curves = shallowRef([curve(0, 1), curve(1, 2)]);
        wrapper = mount(CompareWindow, {
            attachTo: document.body,
            props: {
                title: "XRF",
                position: 1,
                total: 1,
                size: "M",
                folded: null,
            },
            slots: {
                default: () =>
                    h(XyWorkshop, {
                        curves: curves.value,
                        windowId: WINDOW_ID,
                    }),
            },
            global: {
                provide: {
                    [WINDOW_RESIZE_KEY as symbol]: ref(0),
                    [LINKED_SELECTION_KEY as symbol]: fake.linked,
                },
            },
        });
        await flushPromises();
        expect(
            lastDrawing().traces.map((trace) => [trace.name, trace.line.color]),
        ).toEqual([["A2 · S2.csv", COLOURS[1]]]);
        curves.value = [...curves.value, curve(2, 3)];
        await flushPromises();
        expect(
            lastDrawing().traces.map((trace) => [trace.name, trace.line.color]),
        ).toEqual([
            ["A2 · S2.csv", COLOURS[1]],
            ["A3 · S3.csv", COLOURS[2]],
        ]);
    });

    it("hides a curve with the legend's eye by restyling once, no redraw, independent of the focus", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        plotly.react.mockClear();
        plotly.restyle.mockClear();
        const id = curveId(0, 1);
        expect(eyeButton(view, id).attributes("aria-pressed")).toBe("false");

        await eyeButton(view, id).trigger("click");
        await nextFrame();
        await flushPromises();

        expect(plotly.react).not.toHaveBeenCalled();
        expect(plotly.restyle).toHaveBeenCalledTimes(1);
        const [, update] = plotly.restyle.mock.calls[0] as [
            HTMLElement,
            Record<string, unknown[]>,
        ];
        expect(update.opacity).toEqual([0, 1]);
        expect(update.hoverinfo).toEqual(["skip", "all"]);
        expect(eyeButton(view, id).attributes("aria-pressed")).toBe("true");
        expect(view.findAll(".xy-legend .entry.eye-hidden")).toHaveLength(1);

        await eyeButton(view, id).trigger("click");
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalledTimes(2);
        expect(
            (plotly.restyle.mock.calls[1][1] as Record<string, unknown[]>)
                .opacity,
        ).toEqual([1, 1]);
        expect(eyeButton(view, id).attributes("aria-pressed")).toBe("false");
    });

    it("gives a hidden curve an empty hovertemplate so Plotly reads its hoverinfo skip", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls.at(-1)?.[1] as {
            hovertemplate: string[];
            hoverinfo: string[];
        };
        expect(update.hoverinfo).toEqual(["skip", "all"]);
        expect(update.hovertemplate[0]).toBe("");
        expect(update.hovertemplate[1]).toContain("A2");
    });

    it("gives a hidden curve back its hovertemplate and hoverinfo all when shown again", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const id = curveId(0, 1);
        await eyeButton(view, id).trigger("click");
        await nextFrame();
        await flushPromises();
        await eyeButton(view, id).trigger("click");
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls.at(-1)?.[1] as {
            hovertemplate: string[];
            hoverinfo: string[];
        };
        expect(update.hoverinfo).toEqual(["all", "all"]);
        expect(update.hovertemplate[0]).not.toBe("");
        expect(update.hovertemplate[0]).toContain("A1");
    });

    it("recomputes the hovermode from the curves currently shown, a relayout with its hovertemplates, never a redraw", async () => {
        const curves = Array.from({ length: 13 }, (_, index) =>
            curve(index, index + 1),
        );
        const view = await mountWorkshop(curves);
        // 13 shown: past the cap, closest from the start.
        expect(lastDrawing().layout.hovermode).toBe("closest");
        plotly.react.mockClear();
        plotly.restyle.mockClear();
        plotly.relayout.mockClear();

        await eyeButton(view, curveId(0, 1)).trigger("click");
        await eyeButton(view, curveId(1, 2)).trigger("click");
        await nextFrame();
        await flushPromises();

        // 11 shown now (13 minus 2 eye-hidden): back under the cap.
        expect(plotly.react).not.toHaveBeenCalled();
        const hoverCall = plotly.restyle.mock.calls.find(
            (call) => "hovertemplate" in (call[1] as Record<string, unknown>),
        );
        expect(hoverCall).toBeDefined();
        const templates = (hoverCall?.[1] as { hovertemplate: string[] })
            .hovertemplate;
        expect(templates[2]).toBe("A3 · %{y:.4~g}<extra></extra>");
        expect(plotly.relayout).toHaveBeenCalledWith(expect.any(HTMLElement), {
            hovermode: "x unified",
        });
    });

    it("keeps an eye-hidden curve hidden and out of hover however the focus lights it", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await flushPromises();
        plotly.restyle.mockClear();

        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await nextFrame();
        await flushPromises();

        const update = plotly.restyle.mock.calls.at(-1)?.[1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity[0]).toBe(0);
        expect(update.hoverinfo[0]).toBe("skip");
        expect(
            view
                .findAll(".xy-legend .entry")
                .find(
                    (entry) =>
                        entry.attributes("data-node") ===
                        analysisNode(analysisHit(1).id),
                )
                ?.attributes("aria-pressed"),
        ).toBe("true");
    });

    it("shows a « Show all spectra » action only once a curve is hidden, and shows every one back", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(view.find(".xy-legend .show-all").exists()).toBe(false);
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await flushPromises();
        expect(view.find(".xy-legend .show-all").exists()).toBe(true);

        await view.find(".xy-legend .show-all").trigger("click");
        await flushPromises();
        expect(view.find(".xy-legend .show-all").exists()).toBe(false);
        expect(eyeButton(view, curveId(0, 1)).attributes("aria-pressed")).toBe(
            "false",
        );
    });

    it("keeps the eye's name fixed and states its state through aria-pressed only", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const nameOf = (): string | null | undefined => {
            const id = eyeButton(view, curveId(0, 1)).attributes(
                "aria-labelledby",
            );
            return id ? document.getElementById(id)?.textContent : undefined;
        };
        const before = nameOf();
        expect(before).toContain("Hide A1");
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await flushPromises();
        expect(nameOf()).toBe(before);
        expect(eyeButton(view, curveId(0, 1)).attributes("aria-pressed")).toBe(
            "true",
        );
    });

    it("moves the focus to the legend's first eye button once « Show all spectra » is pressed", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await eyeButton(view, curveId(1, 2)).trigger("click");
        await flushPromises();
        await view.find(".xy-legend .show-all").trigger("click");
        await flushPromises();
        expect(document.activeElement).toBe(
            eyeButton(view, curveId(0, 1)).element,
        );
    });

    it("forgets a curve's eye-hidden state once it leaves the window", async () => {
        const store = useExplorerStore();
        const view = mount(XyWorkshop, {
            attachTo: document.body,
            props: {
                curves: [curve(0, 1), curve(1, 2)],
                windowId: WINDOW_ID,
            },
            global: {
                provide: { [LINKED_SELECTION_KEY as symbol]: fake.linked },
            },
        });
        wrapper = view;
        await flushPromises();
        await eyeButton(view, curveId(0, 1)).trigger("click");
        expect(store.hiddenCurves[WINDOW_ID]).toEqual([curveId(0, 1)]);

        await view.setProps({ curves: [curve(1, 2)] });
        await flushPromises();
        expect(store.hiddenCurves[WINDOW_ID]).toBeUndefined();
    });

    it("offers Hide or Dim for unrelated curves only while a focus is active, Hide by default", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(view.find(".unrelated-mode").classes()).toContain("idle");
        expect(view.find(".unrelated-mode").attributes("inert")).toBeDefined();

        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await flushPromises();
        const mode = view.find(".unrelated-mode");
        expect(mode.classes()).not.toContain("idle");
        expect(mode.attributes("inert")).toBeUndefined();
        expect(mode.find('[data-mode="hide"]').attributes("aria-pressed")).toBe(
            "true",
        );

        plotly.react.mockClear();
        plotly.restyle.mockClear();
        await mode.find('[data-mode="dim"]').trigger("click");
        await nextFrame();
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
        const update = plotly.restyle.mock.calls.at(-1)?.[1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity).toEqual([1, 0.35]);
        expect(update["line.color"]).toEqual([COLOURS[0], CONTEXT]);
        expect(update.hoverinfo).toEqual(["all", "skip"]);

        fake.selection.value = [];
        fake.levels.value = new Map();
        await flushPromises();
        expect(view.find(".unrelated-mode").classes()).toContain("idle");
        expect(view.find(".unrelated-mode").attributes("inert")).toBeDefined();
    });

    it("previews the node of a legend entry or a curve under the mouse, and toggles a clicked curve", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const entry = view.findAll(".xy-legend .entry")[0];
        await entry.trigger("pointerenter", { pointerType: "mouse" });
        await entry.trigger("pointerleave", { pointerType: "mouse" });
        const chart = view.find(".chart").element;
        emitPlotly(chart, "plotly_hover", {
            points: [{ curveNumber: 1, y: 30 }],
            event: { pointerType: "mouse" },
        });
        emitPlotly(chart, "plotly_unhover", { points: [], event: {} });
        emitPlotly(chart, "plotly_click", {
            points: [{ curveNumber: 1, y: 30 }],
            event: {},
        });
        expect(fake.preview.mock.calls).toEqual([
            [
                analysisNode(analysisHit(1).id),
                { pointerType: "mouse", currentTarget: entry.element },
            ],
            [null, { pointerType: "mouse" }],
            [analysisNode(analysisHit(2).id), { pointerType: "mouse" }],
            [null, { pointerType: "mouse" }],
        ]);
        expect(fake.toggle).toHaveBeenCalledWith(
            analysisNode(analysisHit(2).id),
        );
    });

    it("ends the preview it started when it leaves the chart for the table or unmounts, and only then", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(fake.preview).not.toHaveBeenCalled();
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();

        const chart = view.find(".chart").element;
        emitPlotly(chart, "plotly_hover", {
            points: [{ curveNumber: 1, y: 30 }],
            event: { pointerType: "mouse" },
        });
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(fake.preview).toHaveBeenLastCalledWith(null);
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();

        fake.preview.mockClear();
        const entry = view.findAll(".xy-legend .entry")[0];
        await entry.trigger("pointerenter", { pointerType: "mouse" });
        view.unmount();
        wrapper = null;
        expect(fake.preview).toHaveBeenLastCalledWith(null);
    });

    it("marks how the selection links each row of the table layout", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await view.find('[data-action="table"]').trigger("click");
        expect(
            view
                .findAll(".xy-curve-list tbody tr")
                .map((row) => row.attributes("data-rel")),
        ).toEqual(["self", "none"]);
    });

    it("exports the treated values without the offset as CSV, one column pair per curve, marked UTF-8", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        const blobs: Blob[] = [];
        Object.assign(URL, {
            createObjectURL: (blob: Blob) => {
                blobs.push(blob);
                return "blob:csv";
            },
            revokeObjectURL: () => undefined,
        });
        answer(2, jsonResponse(series([4, 5, 6], [5, 10, 20])));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await view.find('[data-layout="offset"]').trigger("click");
        await view.find("select").setValue("normalize-max");
        await view.find('[data-action="csv"]').trigger("click");
        expect([
            ...new Uint8Array(await readBytes(blobs[0])).slice(0, 3),
        ]).toEqual([0xef, 0xbb, 0xbf]);
        expect((await readBlob(blobs[0])).split("\r\n")).toEqual([
            "# The CSV holds the values drawn, treatment included and offset left out: two columns per curve.",
            "A1 · S1.csv · Energy (keV),A1 · S1.csv · Counts [normalised to maximum]," +
                "A2 · S2.csv · Energy (keV),A2 · S2.csv · Counts [normalised to maximum]",
            `1,${1 / 3},4,0.25`,
            "2,1,5,0.5",
            `3,${2 / 3},6,1`,
            "",
        ]);
    });

    it("lists the curves in the table layout, without a chart", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        plotly.react.mockClear();
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(view.find(".chart").exists()).toBe(false);
        expect(
            view.findAll(".xy-curve-list tbody th").map((cell) => cell.text()),
        ).toEqual(["A1 · S1.csv", "A2 · S2.csv"]);
        expect(view.find(".xy-curve-list tbody td.number").text()).toBe("3");
        expect(plotly.react).not.toHaveBeenCalled();
    });

    it("groups the chart tools, each reached with Tab", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const tools = view.find(".toolbar");
        expect(tools.attributes("role")).toBe("group");
        expect(tools.attributes("aria-label")).toBe("Chart tools");
        expect(
            tools
                .findAll("button")
                .every((button) => !button.attributes("tabindex")),
        ).toBe(true);
    });

    it("purges the chart it leaves for the table layout", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const element = view.find(".chart").element;
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        expect(plotly.purge).toHaveBeenCalledWith(element);
    });

    it("draws the chart again at its box's size only when that size changed, and purges it on unmount", async () => {
        const resize = ref(0);
        const view = await mountWorkshop([curve(0, 1)], resize);
        const drawings = plotly.react.mock.calls.length;
        resize.value += 1;
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings);
        const element = view.find(".chart").element;
        Object.defineProperty(element, "clientWidth", { value: 640 });
        Object.defineProperty(element, "clientHeight", { value: 360 });
        resize.value += 1;
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(lastDrawing().layout).toMatchObject({ width: 640, height: 360 });
        resize.value += 1;
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(plotly.Plots.resize).not.toHaveBeenCalled();
        view.unmount();
        wrapper = null;
        expect(plotly.purge).toHaveBeenCalledWith(element);
    });

    it("follows the chart's own box in the observer's callback, before the frame is painted, once per change", async () => {
        const observers: {
            callback: () => void;
            observed: Element[];
            disconnect: () => void;
        }[] = [];
        vi.stubGlobal(
            "ResizeObserver",
            class {
                observed: Element[] = [];
                disconnect = vi.fn();
                callback: () => void;
                constructor(callback: () => void) {
                    this.callback = callback;
                    observers.push(this);
                }
                observe(element: Element) {
                    this.observed.push(element);
                }
                unobserve() {}
            },
        );
        const view = await mountWorkshop([curve(0, 1)]);
        const element = view.find(".chart").element;
        const watcher = observers.find((o) => o.observed.includes(element));
        expect(watcher).toBeDefined();
        const requestFrame = vi.spyOn(window, "requestAnimationFrame");
        const drawings = plotly.react.mock.calls.length;
        watcher!.callback();
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings);
        Object.defineProperty(element, "clientWidth", { value: 640 });
        Object.defineProperty(element, "clientHeight", { value: 210 });
        requestFrame.mockClear();
        watcher!.callback();
        watcher!.callback();
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(lastDrawing().layout).toMatchObject({ width: 640, height: 210 });
        expect(
            plotly.react.mock.invocationCallOrder.at(-1)! <
                (requestFrame.mock.invocationCallOrder[0] ?? Infinity),
        ).toBe(true);
        requestFrame.mockRestore();
        view.unmount();
        wrapper = null;
        expect(watcher!.disconnect).toHaveBeenCalled();
    });

    it("draws small multiples that no longer need a height of their own once, at the height their box shrinks to", async () => {
        const resize = ref(0);
        const view = await mountWorkshop(
            Array.from({ length: 9 }, (_, index) =>
                curve(index % 2, index + 1),
            ),
            resize,
        );
        const element = view.find<HTMLElement>(".chart").element;
        let width = 300;
        Object.defineProperty(element, "clientWidth", { get: () => width });
        Object.defineProperty(element, "clientHeight", {
            get: () =>
                element.style.minBlockSize
                    ? parseFloat(element.style.minBlockSize) * 16
                    : 300,
        });
        resize.value += 1;
        await flushPromises();
        const held = parseFloat(element.style.minBlockSize) * 16;
        expect(held).toBeGreaterThan(300);
        expect(lastDrawing().layout).toMatchObject({
            width: 300,
            height: held,
        });
        const drawings = plotly.react.mock.calls.length;

        width = 1200;
        resize.value += 1;
        await flushPromises();
        expect(element.style.minBlockSize).toBe("");
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(lastDrawing().layout).toMatchObject({
            width: 1200,
            height: 300,
        });
        resize.value += 1;
        await flushPromises();
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(plotly.Plots.resize).not.toHaveBeenCalled();
    });

    it("lets held small multiples take the room of a window that grew, in the same callback, without waiting for the window's signal", async () => {
        const observers: { callback: () => void; observed: Element[] }[] = [];
        vi.stubGlobal(
            "ResizeObserver",
            class {
                observed: Element[] = [];
                callback: () => void;
                constructor(callback: () => void) {
                    this.callback = callback;
                    observers.push(this);
                }
                observe(element: Element) {
                    this.observed.push(element);
                }
                disconnect() {}
                unobserve() {}
            },
        );
        const view = await mountWorkshop(
            Array.from({ length: 9 }, (_, index) =>
                curve(index % 2, index + 1),
            ),
        );
        const element = view.find<HTMLElement>(".chart").element;
        const workshop = view.find<HTMLElement>(".xy-workshop").element;
        let natural = 300;
        Object.defineProperty(element, "clientWidth", { value: 300 });
        Object.defineProperty(element, "clientHeight", {
            get: () =>
                element.style.minBlockSize
                    ? parseFloat(element.style.minBlockSize) * 16
                    : natural,
        });
        Object.defineProperty(workshop, "clientWidth", { value: 320 });
        Object.defineProperty(workshop, "clientHeight", {
            get: () => natural + 100,
        });
        const watcher = observers.find((o) => o.observed.includes(element))!;
        expect(watcher.observed).toContain(workshop);
        watcher.callback();
        await flushPromises();
        const held = parseFloat(element.style.minBlockSize) * 16;
        expect(held).toBeGreaterThan(natural);
        const drawings = plotly.react.mock.calls.length;

        natural = held + 200;
        watcher.callback();
        await flushPromises();
        expect(element.style.minBlockSize).toBe("");
        expect(plotly.react.mock.calls.length).toBe(drawings + 1);
        expect(lastDrawing().layout).toMatchObject({
            width: 300,
            height: natural,
        });
    });

    it("keeps small multiples at the height they took, whatever the box they hold open echoes", async () => {
        const observers: { callback: () => void; observed: Element[] }[] = [];
        vi.stubGlobal(
            "ResizeObserver",
            class {
                observed: Element[] = [];
                callback: () => void;
                constructor(callback: () => void) {
                    this.callback = callback;
                    observers.push(this);
                }
                observe(element: Element) {
                    this.observed.push(element);
                }
                disconnect() {}
                unobserve() {}
            },
        );
        const view = await mountWorkshop(
            Array.from({ length: 9 }, (_, index) =>
                curve(index % 2, index + 1),
            ),
        );
        const element = view.find<HTMLElement>(".chart").element;
        Object.defineProperty(element, "clientWidth", { value: 300 });
        Object.defineProperty(element, "clientHeight", {
            get: () =>
                element.style.minBlockSize
                    ? parseFloat(element.style.minBlockSize) * 16
                    : 300,
        });
        const watcher = observers.find((o) => o.observed.includes(element))!;
        watcher.callback();
        await nextFrame();
        const held = element.style.minBlockSize;
        expect(held).not.toBe("");
        const drawings = plotly.react.mock.calls.length;
        for (let turn = 0; turn < 4; turn += 1) {
            watcher.callback();
            await nextFrame();
        }
        expect(element.style.minBlockSize).toBe(held);
        expect(plotly.react.mock.calls.length).toBe(drawings);
    });

    it("aborts the requests of an unmounted window", async () => {
        const signals: AbortSignal[] = [];
        fetchMock.mockImplementation(
            (_url: string, init: RequestInit) =>
                new Promise<Response>(() => {
                    signals.push(init.signal as AbortSignal);
                }),
        );
        const view = await mountWorkshop([curve(0, 1)]);
        view.unmount();
        wrapper = null;
        expect(signals[0].aborted).toBe(true);
    });

    it("draws nothing once its window is gone before Plotly arrives", async () => {
        const waiting: ((module: typeof plotly) => void)[] = [];
        loadPlotly.mockImplementation(
            () => new Promise((resolve) => waiting.push(resolve)),
        );
        const view = await mountWorkshop([curve(0, 1)]);
        expect(waiting.length).toBeGreaterThan(0);
        view.unmount();
        wrapper = null;
        waiting.forEach((resolve) => resolve(plotly));
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
    });

    it("purges a chart whose drawing ends after its window is gone", async () => {
        let drawn: () => void = () => undefined;
        plotly.react.mockImplementationOnce(
            () =>
                new Promise<undefined>(
                    (resolve) => (drawn = () => resolve(undefined)),
                ),
        );
        const view = await mountWorkshop([curve(0, 1)]);
        const element = view.find(".chart").element;
        view.unmount();
        wrapper = null;
        plotly.purge.mockClear();
        drawn();
        await flushPromises();
        expect(plotly.purge).toHaveBeenCalledWith(element);
    });

    it("says so in the window when the chart cannot be drawn", async () => {
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        loadPlotly.mockImplementation(async () => {
            throw new Error("offline");
        });
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        expect(view.find(".draw-failed").text()).toBe(
            "The chart could not be drawn.",
        );
    });

    it("names one spectrum in the chart's label", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        expect(view.find(".chart").attributes("aria-label")).toBe(
            "Chart of 1 spectrum; the Table layout lists its range.",
        );
    });

    it("frees the CSV once the browser has taken it", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        const revoke = vi.fn();
        Object.assign(URL, {
            createObjectURL: () => "blob:csv",
            revokeObjectURL: revoke,
        });
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="csv"]').trigger("click");
        expect(revoke).not.toHaveBeenCalled();
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(revoke).toHaveBeenCalledWith("blob:csv");
    });
});

describe("XyWorkshop XRF lens", () => {
    const FOCUS_1 = "#123456";

    /** Pins an element and lights every curve of the window through its analysis. */
    function pinElement(symbol: string, lit: number[] = [1, 2]): void {
        const node = elementNode(symbol);
        fake.slots.value = [node];
        fake.selection.value = [node];
        fake.levels.value = new Map<NodeId, RelationLevel>([
            [node, "self"],
            ...lit.map(
                (slot) =>
                    [analysisNode(analysisHit(slot).id), "evidence"] as [
                        NodeId,
                        RelationLevel,
                    ],
            ),
        ]);
    }

    async function settle(): Promise<void> {
        await loadLineTable();
        await flushPromises();
        await nextFrame();
        await flushPromises();
    }

    /** The layout part of every `Plotly.update` that carried shapes, in order. */
    function shapeCalls(): Record<string, unknown>[] {
        return plotly.update.mock.calls
            .map(([, , layout]) => layout)
            .filter((layout) => "shapes" in layout);
    }

    beforeEach(() => {
        localStorage.clear();
        reloadXrfSettings();
        document.documentElement.style.setProperty("--focus-1", FOCUS_1);
    });

    afterEach(() => {
        localStorage.clear();
        reloadXrfSettings();
    });

    it("draws an element pin as one update of the shapes alone, no trace change, no relayout, no redraw", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        plotly.react.mockClear();
        plotly.relayout.mockClear();
        plotly.update.mockClear();
        pinElement("Pb");
        await nextFrame();
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
        // A relayout of the whole `shapes` array leaves the X axis with stale shape indices (XyWorkshop `updateShapes`).
        expect(plotly.relayout).not.toHaveBeenCalled();
        expect(plotly.update).toHaveBeenCalledTimes(1);
        const [, traces, update] = plotly.update.mock.calls[0];
        expect(traces).toEqual({});
        expect(Object.keys(update)).toEqual(["shapes"]);
        const shapes = update.shapes as {
            x0: number;
            line: { color: string };
        }[];
        // Pb Mα1 is the one Pb line inside the 1–3 keV of the fixture's spectra.
        const line = shapes.find((shape) => Math.abs(shape.x0 - 2.346) < 0.01);
        expect(line?.line.color).toBe(FOCUS_1);
    });

    it("shows the same shapes again after another redraw, so a redraw never loses the lines", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        plotly.react.mockClear();
        await view.find('[data-layout="offset"]').trigger("click");
        await flushPromises();
        const layout = lastDrawing().layout as unknown as {
            shapes: { x0: number }[];
        };
        expect(layout.shapes.some((s) => Math.abs(s.x0 - 2.346) < 0.01)).toBe(
            true,
        );
    });

    it("draws the same lens with a local reference in the window: lensCurves reads the Selection only", async () => {
        await mountWorkshop([curve(0, 1)]);
        await settle();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        const lensOf = () =>
            JSON.stringify(
                (lastDrawing().layout as unknown as { shapes: unknown }).shapes,
            );
        plotly.react.mockClear();
        await wrapper!.find('[data-layout="offset"]').trigger("click");
        await flushPromises();
        const before = lensOf();
        useLocalReferences(() => WINDOW_ID).add(
            [{ name: "Y", column: 1, x: [1, 2, 3], y: [2, 4, 8] }],
            "ref.csv",
            {
                separator: ",",
                decimalComma: false,
                skipLines: 0,
                xColumn: 0,
                yColumns: [1],
                percent: false,
            },
        );
        await flushPromises();
        expect(lastDrawing().traces).toHaveLength(2);
        expect(lensOf()).toBe(before);
    });

    it("makes at most one shapes update and never a redraw for a pin of an analysis, whose hidden curves drop their instrument ticks", async () => {
        const peakAt = (centre: number) =>
            series(
                Array.from({ length: 2001 }, (_, i) => i / 100),
                Array.from({ length: 2001 }, (_, i) =>
                    Math.round(
                        10 +
                            5000 *
                                Math.exp(
                                    -(((i / 100 - centre) / 0.05) ** 2) / 2,
                                ),
                    ),
                ),
            );
        answer(1, jsonResponse(peakAt(6.4)));
        answer(2, jsonResponse(peakAt(9)));
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        plotly.update.mockClear();
        plotly.react.mockClear();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.slots.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
            [fileNode(uuid(701)), "direct"],
        ]);
        await nextFrame();
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
        const calls = shapeCalls();
        expect(calls).toHaveLength(1);
        const shapes = calls[0].shapes as { x0: number }[];
        // Curve 2's escape (9 − 1.74) is gone with the curve; curve 1's (4.66) stays.
        expect(shapes.some((s) => Math.abs(s.x0 - 7.26) < 0.02)).toBe(false);
        expect(shapes.some((s) => Math.abs(s.x0 - 4.66) < 0.02)).toBe(true);
    });

    it("draws small multiples with the lens labels already laid out for each panel, so no shapes update follows", async () => {
        const wide = series(
            Array.from({ length: 151 }, (_, i) => 1 + i / 10),
            Array.from({ length: 151 }, () => 10),
        );
        answer(1, jsonResponse(wide));
        answer(2, jsonResponse(wide));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        const element = view.find(".chart").element as HTMLElement;
        Object.defineProperty(element, "clientWidth", {
            value: 500,
            configurable: true,
        });
        Object.defineProperty(element, "_fullLayout", {
            configurable: true,
            get: () => {
                const layout = plotly.react.mock.calls.at(-1)?.[2];
                const widths = panelWidths(
                    { layout } as unknown as Figure,
                    element.clientWidth,
                );
                return Object.fromEntries(
                    Object.entries(widths).map(([suffix, width]) => [
                        `xaxis${suffix}`,
                        { range: [1, 16], autorange: true, _length: width },
                    ]),
                );
            },
        });
        pinElement("Pb");
        await nextFrame();
        await flushPromises();
        plotly.update.mockClear();
        await view.find('[data-layout="multiples"]').trigger("click");
        await flushPromises();
        await nextFrame();
        await flushPromises();
        const drawnShapes = lastDrawing().layout as unknown as {
            shapes?: unknown[];
        };
        expect(drawnShapes.shapes?.length ?? 0).toBeGreaterThan(0);
        expect(shapeCalls()).toEqual([]);
    });

    it("draws an element added to the lens without touching the focus", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        plotly.update.mockClear();
        const input = view.find(".xrf-strip input");
        await input.setValue("Pb");
        await input.trigger("keydown", { key: "Enter" });
        await nextFrame();
        await flushPromises();
        expect(shapeCalls()).toHaveLength(1);
        expect(fake.toggle).not.toHaveBeenCalled();
        expect(fake.selection.value).toEqual([]);
        expect(view.find(".xrf-strip li.element").text()).toContain("Pb");
    });

    it("shows no lens controls, strip or shapes for a spectrum that is not XRF", async () => {
        const view = await mountWorkshop([
            curve(0, 1, {
                presetKey: "ftir",
                axisKey: "transmittance|wavenumber (cm-1)|desc",
            }),
        ]);
        await flushPromises();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        expect(view.find(".xrf-lens-controls").exists()).toBe(false);
        expect(view.find(".xrf-strip").exists()).toBe(false);
        expect(
            (lastDrawing().layout as unknown as { shapes?: unknown }).shapes,
        ).toBeUndefined();
        expect(shapeCalls()).toEqual([]);
    });

    it("lays the Y axis on a log scale through a redraw, the hover reading the real values", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        plotly.react.mockClear();
        await view.find('[data-scale="log"]').trigger("click");
        await flushPromises();
        expect(plotly.react).toHaveBeenCalledTimes(1);
        const { traces, layout } = lastDrawing();
        expect(layout.yaxis).toMatchObject({ type: "log" });
        expect(traces[0].customdata).toEqual([10, 30, 20]);
        expect(traces[0].hovertemplate).toContain("%{customdata:");
        expect(view.find('[data-scale="log"]').attributes("aria-pressed")).toBe(
            "true",
        );
        plotly.restyle.mockClear();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls[0][1] as {
            hovertemplate: string[];
        };
        expect(update.hovertemplate[0]).toContain("%{customdata:");
    });

    it("picks the curve nearest the pointer on a log axis, whatever the axis maps", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        await view.find('[data-scale="log"]').trigger("click");
        await flushPromises();
        // Plotly: c2p takes data values (linear or log), l2p takes linearised ones.
        const yaxis = {
            c2p: (value: number) => 100 - Math.log10(value) * 30,
            l2p: (value: number) => 100 - value * 30,
            _offset: 0,
        };
        emitPlotly(view.find(".chart").element, "plotly_click", {
            points: [
                { curveNumber: 0, x: 2, y: 1000, yaxis },
                { curveNumber: 1, x: 2, y: 10, yaxis },
            ],
            event: { clientY: 15 },
        });
        expect(fake.toggle).toHaveBeenCalledWith(
            analysisNode(analysisHit(1).id),
        );
    });

    it("keeps the energy range through a Log toggle, a preset or a zoom by hand", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        await view.find('[data-range="5-15"]').trigger("click");
        await flushPromises();
        plotly.relayout.mockClear();
        plotly.react.mockClear();
        await view.find('[data-scale="log"]').trigger("click");
        await flushPromises();
        expect(plotly.react).toHaveBeenCalledTimes(1);
        expect(plotly.relayout).toHaveBeenCalledWith(
            expect.any(HTMLElement),
            expect.objectContaining({
                "xaxis.range": [5, 15],
                "yaxis.autorange": true,
                "yaxis.tickmode": "array",
            }),
        );
        expect(
            view.find('[data-range="5-15"]').attributes("aria-pressed"),
        ).toBe("true");
        expect(view.find('[data-action="reset"]').exists()).toBe(true);

        const chart = view.find(".chart").element;
        Object.assign(chart, {
            _fullLayout: {
                xaxis: { range: [1.5, 2.5], autorange: false, _length: 400 },
            },
        });
        emitPlotly(chart, "plotly_relayout", {
            "xaxis.range[0]": 1.5,
            "xaxis.range[1]": 2.5,
        });
        await flushPromises();
        plotly.relayout.mockClear();
        await view.find('[data-scale="linear"]').trigger("click");
        await flushPromises();
        expect(plotly.relayout).toHaveBeenCalledWith(expect.any(HTMLElement), {
            "xaxis.range": [1.5, 2.5],
            "yaxis.range": [0, 31.5],
        });
        expect(
            view.find('[data-range="custom"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("goes back to the full range through a Log toggle when none was chosen", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        plotly.relayout.mockClear();
        await view.find('[data-scale="log"]').trigger("click");
        await flushPromises();
        expect(plotly.relayout).not.toHaveBeenCalled();
        expect(
            view.find('[data-range="full"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("does not offer the log scale with Offset, and says why", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        await view.find('[data-scale="log"]').trigger("click");
        await flushPromises();
        plotly.react.mockClear();
        await view.find('[data-layout="offset"]').trigger("click");
        await flushPromises();
        expect(plotly.react).toHaveBeenCalledTimes(1);
        expect(lastDrawing().layout.yaxis).not.toHaveProperty("type");
        plotly.react.mockClear();
        const log = view.find('[data-scale="log"]');
        expect(log.attributes("aria-disabled")).toBe("true");
        expect(log.attributes("aria-pressed")).toBe("false");
        expect(view.find(".xrf-lens-controls").text()).toContain(
            "Not available with Offset",
        );
        await log.trigger("click");
        await flushPromises();
        expect(plotly.react).not.toHaveBeenCalled();
    });

    it("sets an energy range by a relayout of the X axis, which counts as a zoom", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        plotly.relayout.mockClear();
        plotly.react.mockClear();
        await view.find('[data-range="5-15"]').trigger("click");
        await flushPromises();
        expect(plotly.relayout).toHaveBeenCalledWith(expect.any(HTMLElement), {
            "xaxis.range": [5, 15],
            "yaxis.autorange": true,
        });
        expect(plotly.react).not.toHaveBeenCalled();
        expect(
            view.find('[data-range="5-15"]').attributes("aria-pressed"),
        ).toBe("true");
        expect(view.find('[data-action="reset"]').exists()).toBe(true);
        await view.find('[data-range="full"]').trigger("click");
        await flushPromises();
        expect(plotly.relayout).toHaveBeenLastCalledWith(
            expect.any(HTMLElement),
            { "xaxis.autorange": true, "yaxis.autorange": true },
        );
        expect(view.find('[data-action="reset"]').exists()).toBe(false);
    });

    describe("counts range follows the energy window", () => {
        const WIDE = series(
            [1, 4, 6, 8, 10, 14, 16],
            [900, 80, 50, 200, 120, 60, 999],
        );

        async function mountWide(): Promise<VueWrapper> {
            answer(1, jsonResponse(WIDE));
            const view = await mountWorkshop([curve(0, 1)]);
            await settle();
            plotly.relayout.mockClear();
            plotly.react.mockClear();
            return view;
        }

        it("fits the counts axis to the data inside a preset, with 5 % of headroom, in the same relayout", async () => {
            const view = await mountWide();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            expect(plotly.relayout).toHaveBeenCalledTimes(1);
            expect(plotly.relayout).toHaveBeenCalledWith(
                expect.any(HTMLElement),
                { "xaxis.range": [5, 15], "yaxis.range": [0, 210] },
            );
            expect(plotly.react).not.toHaveBeenCalled();
        });

        it("gives the autorange back on « Toute la plage »", async () => {
            const view = await mountWide();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            await view.find('[data-range="full"]').trigger("click");
            await flushPromises();
            expect(plotly.relayout).toHaveBeenLastCalledWith(
                expect.any(HTMLElement),
                { "xaxis.autorange": true, "yaxis.autorange": true },
            );
        });

        it("fits again in log10 through a Log toggle, keeping the energy range", async () => {
            const view = await mountWide();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            plotly.relayout.mockClear();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            const [, update] = plotly.relayout.mock.calls.at(-1) as [
                HTMLElement,
                Record<string, unknown>,
            ];
            expect(update["xaxis.range"]).toEqual([5, 15]);
            const [from, to] = update["yaxis.range"] as number[];
            expect(from).toBeLessThan(Math.log10(50));
            expect(from).toBeGreaterThan(Math.log10(50) - 0.2);
            expect(to).toBeGreaterThan(Math.log10(200));
            expect(to).toBeLessThan(Math.log10(200) + 0.2);
        });

        it("fits the counts axis after a drag of the energy axis alone, but leaves a box zoom's own counts range", async () => {
            const view = await mountWide();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                },
            });
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 5,
                "xaxis.range[1]": 15,
            });
            await flushPromises();
            await nextFrame();
            await flushPromises();
            expect(plotly.relayout).toHaveBeenCalledWith(chart, {
                "yaxis.range": [0, 210],
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 5,
                "xaxis.range[1]": 15,
                "yaxis.range[0]": 10,
                "yaxis.range[1]": 100,
            });
            await flushPromises();
            expect(plotly.relayout).not.toHaveBeenCalled();
        });

        it("gives the counts autorange back when the energy axis returns to its autorange", async () => {
            const view = await mountWide();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [0, 20], autorange: true, _length: 400 },
                },
            });
            emitPlotly(chart, "plotly_relayout", { "xaxis.autorange": true });
            await flushPromises();
            expect(plotly.relayout).toHaveBeenCalledWith(chart, {
                "yaxis.autorange": true,
            });
        });
    });

    it("shows « Custom » once the reader zooms by hand, and « Reset the zoom » goes back to the full range", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        emitPlotly(view.find(".chart").element, "plotly_relayout", {
            "xaxis.range[0]": 1.5,
            "xaxis.range[1]": 2.5,
        });
        await flushPromises();
        const custom = view.find('[data-range="custom"]');
        expect(custom.attributes("aria-pressed")).toBe("true");
        expect(custom.text()).toBe("Custom");
        await view.find('[data-action="reset"]').trigger("click");
        await flushPromises();
        expect(view.find('[data-range="custom"]').exists()).toBe(false);
        expect(
            view.find('[data-range="full"]').attributes("aria-pressed"),
        ).toBe("true");
    });

    it("exports the PNG with the lens shapes shown now and the line table's source", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const [figure] = plotly.toImage.mock.calls[0] as unknown as [
            {
                layout: LayoutCall & { shapes: { x0: number }[] };
            },
        ];
        expect(
            figure.layout.shapes.some((s) => Math.abs(s.x0 - 2.346) < 0.01),
        ).toBe(true);
        expect(figure.layout.title?.subtitle.text).toMatch(
            /Lines: XrayDB .* \(CC0\), Elam, Ravel &amp; Sieber 2002$/,
        );
    });

    it("names the elements drawn in the chart's label", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await settle();
        pinElement("Pb", [1]);
        await flushPromises();
        expect(view.find(".chart").attributes("aria-label")).toContain(
            "XRF lines drawn: Pb; listed below the chart.",
        );
    });

    it("dims the curves an element focus does not light instead of hiding them, and keeps the Hide switch off", async () => {
        const view = await mountWorkshop([
            curve(0, 1),
            curve(1, 2),
            curve(9, 3),
        ]);
        await settle();
        plotly.restyle.mockClear();
        pinElement("Pb", [1]);
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls[0][1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity).toEqual([1, 0.35, 0.35]);
        expect(update["line.color"]).toEqual([COLOURS[0], CONTEXT, CONTEXT]);
        const hide = view.find('[data-mode="hide"]');
        expect(hide.attributes("aria-disabled")).toBe("true");
        const tip = view.find(`[id="${hide.attributes("aria-describedby")}"]`);
        expect(tip.text()).toBe(
            "Not available while only elements are in the focus: the lens draws them on every spectrum",
        );
        expect(view.find('[data-mode="dim"]').attributes("aria-pressed")).toBe(
            "true",
        );
        await hide.trigger("click");
        expect(plotly.react).toHaveBeenCalledTimes(1);
    });

    it("still hides the curves an analysis focus does not light", async () => {
        await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await settle();
        plotly.restyle.mockClear();
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await nextFrame();
        await flushPromises();
        const update = plotly.restyle.mock.calls[0][1] as Record<
            string,
            unknown[]
        >;
        expect(update.opacity).toEqual([1, 0]);
    });

    describe("counts range and zoom state", () => {
        const LOW = series([1, 6, 8, 10, 16], [10, 50, 200, 120, 5]);
        const HIGH = series([1, 6, 8, 10, 16], [10, 50, 5000, 120, 5]);

        async function mountTwo(): Promise<VueWrapper> {
            answer(1, jsonResponse(LOW));
            answer(2, jsonResponse(HIGH));
            const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
            await settle();
            return view;
        }

        it("fits the counts axis again when a curve comes back inside the energy window", async () => {
            const view = await mountTwo();
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            expect(plotly.relayout).toHaveBeenLastCalledWith(
                expect.any(HTMLElement),
                { "xaxis.range": [5, 15], "yaxis.range": [0, 210] },
            );
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                    yaxis: { range: [0, 210], autorange: false, _length: 300 },
                },
            });
            plotly.relayout.mockClear();
            plotly.react.mockClear();
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await flushPromises();
            expect(plotly.react).not.toHaveBeenCalled();
            expect(plotly.relayout).toHaveBeenCalledWith(chart, {
                "yaxis.range": [0, 5250],
            });
        });

        it("gives a log counts axis fitted again the ticks of its new range", async () => {
            const view = await mountTwo();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            const narrow = plotly.relayout.mock.calls.at(-1)![1] as Record<
                string,
                number[]
            >;
            expect(narrow["yaxis.tickmode"]).toBe("array");
            expect(narrow["yaxis.ticktext"]).toEqual(
                expect.arrayContaining(["50", "100", "150", "200"]),
            );
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                    yaxis: {
                        range: narrow["yaxis.range"],
                        autorange: false,
                        _length: 300,
                    },
                },
            });
            plotly.relayout.mockClear();
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await flushPromises();
            const wide = plotly.relayout.mock.calls.find(
                ([element, update]) =>
                    element === chart && "yaxis.range" in update,
            )![1] as Record<string, unknown>;
            expect(wide["yaxis.ticktext"]).toEqual(
                expect.arrayContaining(["10", "100", "1000"]),
            );
            expect(wide["yaxis.tickvals"]).not.toContain(200);
        });

        it("keeps the ticks of a fitted log counts axis through a redraw for a new size", async () => {
            answer(1, jsonResponse(LOW));
            const resize = ref(0);
            const view = await mountWorkshop([curve(0, 1)], resize);
            await settle();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            const fitted = plotly.relayout.mock.calls.at(-1)![1] as Record<
                string,
                unknown
            >;
            expect(fitted).toMatchObject({ "yaxis.tickmode": "array" });
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                    yaxis: {
                        range: fitted["yaxis.range"],
                        autorange: false,
                        _length: 300,
                    },
                },
            });
            Object.defineProperty(chart, "clientWidth", { value: 640 });
            Object.defineProperty(chart, "clientHeight", { value: 360 });
            plotly.react.mockClear();
            plotly.relayout.mockClear();
            resize.value += 1;
            await flushPromises();
            expect(plotly.react).toHaveBeenCalledTimes(1);
            expect(plotly.relayout).toHaveBeenCalledWith(
                chart,
                expect.objectContaining({
                    "yaxis.range": fitted["yaxis.range"],
                    "yaxis.tickmode": "array",
                    "yaxis.ticktext": fitted["yaxis.ticktext"],
                }),
            );
        });

        it("leaves the counts axis alone when a curve changes under the full range", async () => {
            const view = await mountTwo();
            plotly.relayout.mockClear();
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await flushPromises();
            expect(
                plotly.relayout.mock.calls.filter(([, update]) =>
                    Object.keys(update).some((key) => key.startsWith("yaxis")),
                ),
            ).toEqual([]);
        });

        function yUpdates(): Record<string, unknown>[] {
            return plotly.relayout.mock.calls
                .map(([, update]) => update as Record<string, unknown>)
                .filter((update) =>
                    Object.keys(update).some((key) => key.startsWith("yaxis")),
                );
        }

        async function boxZoomed(view: VueWrapper): Promise<HTMLElement> {
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                    yaxis: { range: [0, 40], autorange: false, _length: 300 },
                },
            });
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 5,
                "xaxis.range[1]": 15,
                "yaxis.range[0]": 0,
                "yaxis.range[1]": 40,
            });
            await flushPromises();
            plotly.relayout.mockClear();
            return chart as HTMLElement;
        }

        it("keeps the counts range of a box zoom through a hover preview", async () => {
            const view = await mountTwo();
            await boxZoomed(view);
            fake.previewLevels.value = new Map([[fileNode(uuid(702)), "self"]]);
            await nextFrame();
            await flushPromises();
            expect(plotly.restyle).toHaveBeenCalled();
            expect(yUpdates()).toEqual([]);
        });

        it("keeps the counts range of a box zoom when a curve is hidden or comes back", async () => {
            const view = await mountTwo();
            await boxZoomed(view);
            await eyeButton(view, curveId(1, 2)).trigger("click");
            await nextFrame();
            await flushPromises();
            expect(yUpdates()).toEqual([]);
        });

        it("keeps the counts range after a preset when only the emphasis changes", async () => {
            const view = await mountTwo();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            plotly.relayout.mockClear();
            fake.previewLevels.value = new Map([[fileNode(uuid(702)), "self"]]);
            await nextFrame();
            await flushPromises();
            expect(plotly.restyle).toHaveBeenCalled();
            expect(yUpdates()).toEqual([]);
        });

        it("does not read the programmatic relayout after a press that ended in a click as a slipped zoom", async () => {
            const view = await mountTwo();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [1, 16], autorange: true, _length: 400 },
                    yaxis: { range: [0, 5250], autorange: true, _length: 300 },
                },
            });
            emitPlotly(chart, "plotly_hover", {
                points: [{ curveNumber: 1, y: 30 }],
                event: { pointerType: "mouse" },
            });
            chart.dispatchEvent(new Event("pointerdown"));
            emitPlotly(chart, "plotly_click", {
                points: [{ curveNumber: 1, x: 8, y: 30 }],
                event: {},
            });
            expect(fake.toggle).toHaveBeenCalledTimes(1);
            plotly.relayout.mockClear();
            plotly.relayout.mockImplementationOnce(
                async (target: HTMLElement) => {
                    emitPlotly(target, "plotly_relayout", {
                        "xaxis.range[0]": 5,
                        "xaxis.range[1]": 15,
                        "yaxis.range[0]": 0,
                        "yaxis.range[1]": 200,
                    });
                },
            );
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            expect(fake.toggle).toHaveBeenCalledTimes(1);
            expect(
                plotly.relayout.mock.calls.filter(([, update]) =>
                    Object.prototype.hasOwnProperty.call(
                        update,
                        "xaxis.autorange",
                    ),
                ),
            ).toEqual([]);
        });

        it("does not read a relayout of its own as a slipped zoom while a press is still held", async () => {
            const view = await mountTwo();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [1, 16], autorange: true, _length: 400 },
                    yaxis: { range: [0, 5250], autorange: true, _length: 300 },
                },
            });
            emitPlotly(chart, "plotly_hover", {
                points: [{ curveNumber: 1, y: 30 }],
                event: { pointerType: "mouse" },
            });
            chart.dispatchEvent(new Event("pointerdown"));
            plotly.relayout.mockClear();
            plotly.relayout.mockImplementationOnce(
                async (target: HTMLElement) => {
                    emitPlotly(target, "plotly_relayout", {
                        "xaxis.range[0]": 5,
                        "xaxis.range[1]": 15,
                        "yaxis.range[0]": 0,
                        "yaxis.range[1]": 200,
                    });
                },
            );
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            expect(fake.toggle).not.toHaveBeenCalled();
            expect(
                plotly.relayout.mock.calls.filter(([, update]) =>
                    Object.prototype.hasOwnProperty.call(
                        update,
                        "xaxis.autorange",
                    ),
                ),
            ).toEqual([]);
        });

        it("keeps « Reset the zoom » when the counts fit of a grid panel with nothing in the window echoes an autorange", async () => {
            const view = await mountTwo();
            await view.find('[data-layout="multiples"]').trigger("click");
            await flushPromises();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 7], autorange: false, _length: 400 },
                    xaxis2: { range: [5, 7], autorange: false, _length: 400 },
                    yaxis: { range: [0, 210], autorange: true, _length: 300 },
                    yaxis2: { range: [0, 210], autorange: true, _length: 300 },
                },
            });
            answer(1, jsonResponse(LOW));
            plotly.relayout.mockImplementationOnce(
                async (target: HTMLElement) => {
                    emitPlotly(target, "plotly_relayout", {
                        "yaxis.range[0]": 0,
                        "yaxis.range[1]": 60,
                        "yaxis2.autorange": true,
                    });
                },
            );
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 5,
                "xaxis.range[1]": 7,
            });
            await flushPromises();
            expect(view.find('[data-action="reset"]').exists()).toBe(true);
        });
    });

    it("lists in the strip the instrument peaks inside the energy window shown, all of them on the full range", async () => {
        const wide = series(
            Array.from({ length: 450 }, (_, i) => 1 + i / 10),
            Array.from({ length: 450 }, () => 10),
        );
        answer(1, jsonResponse(wide));
        const xrf = {
            ...curve(0, 1),
            excitation: { anode: "Rh", kV: 40, source: "conditions" as const },
        };
        const view = await mountWorkshop([xrf]);
        await settle();
        const listed = () => view.find("li.instrument");
        expect(listed().text()).toContain("Rh Kα1 20.22 keV");
        await view.find('[data-range="5-15"]').trigger("click");
        await flushPromises();
        expect(listed().exists()).toBe(false);
        await view.find('[data-range="full"]').trigger("click");
        await flushPromises();
        expect(listed().text()).toContain("Rh Kα1 20.22 keV");
    });

    describe("log ticks follow the range shown", () => {
        const COUNTS = series(
            Array.from({ length: 201 }, (_, i) => i / 10),
            Array.from({ length: 201 }, (_, i) => 2 + i * 50),
        );

        async function mountLog(
            curves = [curve(0, 1)],
        ): Promise<{ view: VueWrapper; chart: Element }> {
            answer(1, jsonResponse(COUNTS));
            answer(2, jsonResponse(COUNTS));
            const view = await mountWorkshop(curves);
            await settle();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            return { view, chart: view.find(".chart").element };
        }

        /** The tick relayouts made on `chart`, by axis name. */
        function tickCalls(chart: Element): Record<string, unknown>[] {
            return plotly.relayout.mock.calls
                .filter(
                    ([element, update]) =>
                        element === chart &&
                        Object.keys(update).some((key) =>
                            key.endsWith(".tickvals"),
                        ),
                )
                .map(([, update]) => update);
        }

        it("ticks a box zoom by hand inside one decade by round steps, labelled", async () => {
            const { chart } = await mountLog();
            const range: [number, number] = [
                Math.log10(1500),
                Math.log10(9000),
            ];
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [3, 9], autorange: false, _length: 400 },
                    yaxis: {
                        type: "log",
                        range,
                        autorange: false,
                        _length: 300,
                        tickvals: [1, 10, 100, 1000, 10000],
                        ticktext: ["1", "10", "100", "1000", "10k"],
                    },
                },
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 3,
                "xaxis.range[1]": 9,
                "yaxis.range[0]": range[0],
                "yaxis.range[1]": range[1],
            });
            await flushPromises();
            const [update] = tickCalls(chart);
            expect(update).toEqual(logTickUpdate("yaxis", range, "en"));
            expect(update["yaxis.ticktext"]).toEqual(
                expect.arrayContaining(["2000", "4000", "6000", "8000"]),
            );
            expect(update).not.toHaveProperty("yaxis.range");
        });

        it("ticks a double-click back to the whole range by its decades, never a bare mantissa", async () => {
            const { chart } = await mountLog();
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [0, 20], autorange: true, _length: 400 },
                    yaxis: {
                        type: "log",
                        range: [0.2, 4.1],
                        autorange: true,
                        _length: 300,
                        tickvals: [2000, 4000, 6000, 8000],
                        ticktext: ["2000", "4000", "6000", "8000"],
                    },
                },
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.autorange": true,
                "yaxis.autorange": true,
            });
            await flushPromises();
            const [update] = tickCalls(chart);
            expect(update["yaxis.ticktext"]).toEqual(
                expect.arrayContaining(["10", "100", "1000", "10k"]),
            );
            expect(update["yaxis.tickvals"]).not.toContain(2);
            expect(update["yaxis.tickvals"]).not.toContain(2000);
            expect(update["yaxis.minor.tickvals"]).toContain(2000);
        });

        it("ticks only the panel of the grid whose counts range changed", async () => {
            const { view, chart } = await mountLog([curve(0, 1), curve(1, 2)]);
            await view.find('[data-layout="multiples"]').trigger("click");
            await flushPromises();
            const log = (range: number[]) => ({
                type: "log",
                range,
                autorange: false,
                _length: 120,
            });
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [0, 20], autorange: true, _length: 300 },
                    xaxis2: { range: [0, 20], autorange: true, _length: 300 },
                    yaxis: log([0.3, 4]),
                    yaxis2: log([3.2, 3.9]),
                },
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "yaxis2.range[0]": 3.2,
                "yaxis2.range[1]": 3.9,
            });
            await flushPromises();
            const calls = tickCalls(chart);
            expect(calls).toHaveLength(1);
            expect(
                Object.keys(calls[0]).every((key) => key.startsWith("yaxis2.")),
            ).toBe(true);
        });

        it("leaves a linear counts axis and ticks already shown alone", async () => {
            const { view, chart } = await mountLog();
            const range: [number, number] = [
                Math.log10(1500),
                Math.log10(9000),
            ];
            const shown = logTickUpdate("yaxis", range, "en");
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [3, 9], autorange: false, _length: 400 },
                    yaxis: {
                        type: "log",
                        range,
                        autorange: false,
                        _length: 300,
                        tickvals: shown["yaxis.tickvals"],
                        ticktext: shown["yaxis.ticktext"],
                        minor: { tickvals: shown["yaxis.minor.tickvals"] },
                    },
                },
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "yaxis.range[0]": range[0],
                "yaxis.range[1]": range[1],
            });
            await flushPromises();
            expect(tickCalls(chart)).toEqual([]);

            await view.find('[data-scale="linear"]').trigger("click");
            await flushPromises();
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [3, 9], autorange: false, _length: 400 },
                    yaxis: {
                        type: "linear",
                        range: [1500, 9000],
                        autorange: false,
                        _length: 300,
                    },
                },
            });
            plotly.relayout.mockClear();
            emitPlotly(chart, "plotly_relayout", {
                "yaxis.range[0]": 1500,
                "yaxis.range[1]": 9000,
            });
            await flushPromises();
            expect(tickCalls(chart)).toEqual([]);
            const drawn = lastDrawing().layout.yaxis as Record<string, unknown>;
            expect(drawn).not.toHaveProperty("tickvals");
            expect(drawn).not.toHaveProperty("tickmode");
        });
    });

    describe("planned and live lens drawings", () => {
        it("lays out small multiples of unequal extents on the range their matched X axes share, so no shapes update follows", async () => {
            const over = (to: number) =>
                series(
                    Array.from({ length: to * 10 + 1 }, (_, i) => i / 10),
                    Array.from({ length: to * 10 + 1 }, () => 10),
                );
            answer(1, jsonResponse(over(40)));
            answer(2, jsonResponse(over(20)));
            writeXrfSettings({
                detector: "sdd",
                anodes: {},
                elements: ["Pb", "Fe", "Cu", "Zn", "Ca", "Hg", "Sn", "Ag"],
            });
            reloadXrfSettings();
            const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
            await settle();
            const element = view.find(".chart").element as HTMLElement;
            Object.defineProperty(element, "clientWidth", {
                value: 500,
                configurable: true,
            });
            Object.defineProperty(element, "_fullLayout", {
                configurable: true,
                get: () => {
                    const layout = plotly.react.mock.calls.at(-1)?.[2];
                    const widths = panelWidths(
                        { layout } as unknown as Figure,
                        element.clientWidth,
                    );
                    return Object.fromEntries(
                        Object.entries(widths).map(([suffix, width]) => [
                            `xaxis${suffix}`,
                            { range: [0, 40], autorange: true, _length: width },
                        ]),
                    );
                },
            });
            plotly.update.mockClear();
            await view.find('[data-layout="multiples"]').trigger("click");
            await flushPromises();
            await nextFrame();
            await flushPromises();
            const drawnShapes = lastDrawing().layout as unknown as {
                shapes?: unknown[];
            };
            expect(drawnShapes.shapes?.length ?? 0).toBeGreaterThan(0);
            expect(shapeCalls()).toEqual([]);
        });

        it("lays out a stacked chart for the margins Plotly drew, the Y labels' included", async () => {
            const resize = ref(0);
            answer(
                1,
                jsonResponse(
                    series(
                        Array.from({ length: 201 }, (_, i) => i / 10),
                        Array.from({ length: 201 }, () => 10),
                    ),
                ),
            );
            writeXrfSettings({
                detector: "sdd",
                anodes: {},
                elements: ["Pb", "Fe", "Cu", "Zn", "Ca", "Hg", "Sn", "Ag"],
            });
            reloadXrfSettings();
            const view = await mountWorkshop([curve(0, 1)], resize);
            await settle();
            const element = view.find(".chart").element as HTMLElement;
            const margins = { l: 61, r: 56 };
            let width = 360;
            Object.defineProperty(element, "clientWidth", {
                configurable: true,
                get: () => width,
            });
            Object.defineProperty(element, "clientHeight", {
                configurable: true,
                value: 300,
            });
            Object.defineProperty(element, "_fullLayout", {
                configurable: true,
                get: () => ({
                    _size: margins,
                    xaxis: {
                        range: [0, 20],
                        autorange: true,
                        _length: width - margins.l - margins.r,
                    },
                }),
            });
            resize.value += 1;
            await flushPromises();
            await nextFrame();
            await flushPromises();
            width = 640;
            plotly.update.mockClear();
            plotly.react.mockClear();
            resize.value += 1;
            await flushPromises();
            await nextFrame();
            await flushPromises();
            expect(plotly.react).toHaveBeenCalledTimes(1);
            expect(shapeCalls()).toEqual([]);
        });

        it("announces marks left out from the drawing shown only, never from the planned one", async () => {
            const wide = series(
                Array.from({ length: 401 }, (_, i) => i / 20),
                Array.from({ length: 401 }, () => 10),
            );
            const slots = [0, 1, 2, 3];
            slots.forEach((slot) => answer(slot + 1, jsonResponse(wide)));
            writeXrfSettings({
                detector: "sdd",
                anodes: {},
                elements: [
                    [
                        "Pb",
                        "Fe",
                        "Cu",
                        "Zn",
                        "Ca",
                        "Hg",
                        "Sn",
                        "Ag",
                        "Au",
                        "Ti",
                    ],
                    ["Mn", "Cr", "Co", "Ni", "As", "Sr", "Ba", "K", "S", "Cl"],
                    ["Bi", "Sb", "Se", "Br", "Rb", "Zr", "Mo", "Cd", "W", "Pt"],
                ].flat(),
            });
            reloadXrfSettings();
            const view = await mountWorkshop(
                slots.map((slot) => curve(slot, slot + 1)),
            );
            await settle();
            const region = view.find("p.left-out").element;
            const element = view.find(".chart").element as HTMLElement;
            const said: string[] = [];
            const observer = new MutationObserver(() => {
                said.push(region.textContent ?? "");
            });
            observer.observe(region, {
                childList: true,
                subtree: true,
                characterData: true,
            });
            const shown = (range: [number, number], autorange: boolean) =>
                Object.fromEntries(
                    ["", "2", "3", "4"].map((suffix) => [
                        `xaxis${suffix}`,
                        { range, autorange, _length: 300 },
                    ]),
                );
            Object.defineProperty(element, "_fullLayout", {
                configurable: true,
                get: () => shown([6.3, 6.5], false),
            });
            await view.find('[data-layout="multiples"]').trigger("click");
            await flushPromises();
            await nextFrame();
            await flushPromises();
            observer.disconnect();
            expect(said.filter((text) => text.trim() !== "")).toEqual([]);
            expect(region.textContent?.trim()).toBe("");
            Object.defineProperty(element, "_fullLayout", {
                configurable: true,
                get: () => shown([0, 20], true),
            });
            pinElement("Pb", [1]);
            await nextFrame();
            await flushPromises();
            expect(region.textContent?.trim()).not.toBe("");
        });
    });

    describe("end labels and the instrument band", () => {
        const peakAt = (centre: number) =>
            series(
                Array.from({ length: 2001 }, (_, i) => i / 100),
                Array.from({ length: 2001 }, (_, i) =>
                    Math.round(
                        10 +
                            5000 *
                                Math.exp(
                                    -(((i / 100 - centre) / 0.05) ** 2) / 2,
                                ),
                    ),
                ),
            );
        const flat = series(
            Array.from({ length: 2001 }, (_, i) => i / 100),
            Array.from({ length: 2001 }, () => 3000),
        );

        function lowestLabel(annotations: { text: string; ay?: number }[]) {
            return (
                annotations.find((note) => note.text.includes("A1"))?.ay ?? 0
            );
        }

        it("lays the end labels above the instrument ticks, and again without them once their curve is hidden, with no redraw", async () => {
            answer(1, jsonResponse(peakAt(6.4)));
            answer(2, jsonResponse(flat));
            const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
            await settle();
            const element = view.find(".chart").element as HTMLElement;
            Object.defineProperty(element, "clientHeight", {
                configurable: true,
                value: 400,
            });
            Object.defineProperty(element, "clientWidth", {
                configurable: true,
                value: 640,
            });
            await view.find('[data-layout="offset"]').trigger("click");
            await flushPromises();
            await view.find('[data-layout="overlay"]').trigger("click");
            await flushPromises();
            await nextFrame();
            await flushPromises();
            const drawn = lastDrawing().layout.annotations;
            expect(lowestLabel(drawn)).toBeLessThan(-30);
            plotly.react.mockClear();
            plotly.update.mockClear();
            await eyeButton(view, curveId(0, 1)).trigger("click");
            await nextFrame();
            await flushPromises();
            await nextFrame();
            await flushPromises();
            expect(plotly.react).not.toHaveBeenCalled();
            const relaid = plotly.update.mock.calls
                .map(([, , layout]) => layout)
                .find((layout) => "annotations" in layout);
            expect(relaid).toBeDefined();
            const notes = relaid!.annotations as {
                text: string;
                ay?: number;
            }[];
            expect(notes).toHaveLength(drawn.length);
            expect(lowestLabel(notes)).toBeGreaterThan(lowestLabel(drawn));
            expect(notes.every((note) => "opacity" in note)).toBe(true);
        });
    });

    describe("local references and the end labels", () => {
        const peakAt = (centre: number) =>
            series(
                Array.from({ length: 2001 }, (_, i) => i / 100),
                Array.from({ length: 2001 }, (_, i) =>
                    Math.round(
                        10 +
                            5000 *
                                Math.exp(
                                    -(((i / 100 - centre) / 0.05) ** 2) / 2,
                                ),
                    ),
                ),
            );
        const flat = series(
            Array.from({ length: 2001 }, (_, i) => i / 100),
            Array.from({ length: 2001 }, () => 3000),
        );

        it("keeps the R labels when a lens rebuild lays the Selection's end labels again", async () => {
            answer(1, jsonResponse(peakAt(6.4)));
            answer(2, jsonResponse(flat));
            useLocalReferences(() => WINDOW_ID).add(
                [{ name: "Y", column: 1, x: [1, 2, 3], y: [2, 4, 8] }],
                "ref.csv",
                {
                    separator: ",",
                    decimalComma: false,
                    skipLines: 0,
                    xColumn: 0,
                    yColumns: [1],
                    percent: false,
                },
            );
            const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
            await settle();
            const element = view.find(".chart").element as HTMLElement;
            Object.defineProperty(element, "clientHeight", {
                configurable: true,
                value: 400,
            });
            Object.defineProperty(element, "clientWidth", {
                configurable: true,
                value: 640,
            });
            await view.find('[data-layout="offset"]').trigger("click");
            await flushPromises();
            await view.find('[data-layout="overlay"]').trigger("click");
            await flushPromises();
            await nextFrame();
            await flushPromises();
            const drawn = lastDrawing().layout.annotations;
            expect(drawn.some((note) => note.text === "R1")).toBe(true);
            plotly.update.mockClear();
            await eyeButton(view, curveId(0, 1)).trigger("click");
            await nextFrame();
            await flushPromises();
            await nextFrame();
            await flushPromises();
            const relaid = plotly.update.mock.calls
                .map(([, , layout]) => layout)
                .find((layout) => "annotations" in layout);
            expect(relaid).toBeDefined();
            const notes = relaid!.annotations as { text: string }[];
            expect(notes).toHaveLength(drawn.length);
            expect(notes.some((note) => note.text === "R1")).toBe(true);
        });
    });

    describe("the chart's own box", () => {
        const PEAK = series(
            Array.from({ length: 71 }, (_, i) => 2 + i / 100),
            Array.from({ length: 71 }, (_, i) => (i === 35 ? 500 : 10)),
        );
        let watcher: { callback: () => void; observed: Element[] };

        async function mountObserved(): Promise<VueWrapper> {
            const observers: (typeof watcher)[] = [];
            vi.stubGlobal(
                "ResizeObserver",
                class {
                    observed: Element[] = [];
                    callback: () => void;
                    constructor(callback: () => void) {
                        this.callback = callback;
                        observers.push(this);
                    }
                    observe(element: Element) {
                        this.observed.push(element);
                    }
                    disconnect() {}
                    unobserve() {}
                },
            );
            answer(1, jsonResponse(PEAK));
            const view = await mountWorkshop([curve(0, 1)]);
            await settle();
            const element = view.find(".chart").element;
            Object.defineProperty(element, "clientWidth", {
                value: 800,
                configurable: true,
            });
            Object.defineProperty(element, "clientHeight", {
                value: 400,
                configurable: true,
            });
            watcher = observers.find((o) => o.observed.includes(element))!;
            watcher.callback();
            await nextFrame();
            await flushPromises();
            return view;
        }

        function resizeTo(view: VueWrapper, height: number): void {
            Object.defineProperty(view.find(".chart").element, "clientHeight", {
                value: height,
                configurable: true,
            });
            watcher.callback();
        }

        it("keeps the energy range the reader chose through a resize, with the identifier opening below the chart", async () => {
            const view = await mountObserved();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                    yaxis: { range: [0, 210], autorange: false, _length: 300 },
                },
            });
            await view.find('[data-action="identify"]').trigger("click");
            emitPlotly(chart, "plotly_click", {
                points: [{ curveNumber: 0, x: 2.33, y: 10 }],
                event: {},
            });
            await flushPromises();
            expect(view.find('[role="dialog"]').exists()).toBe(true);
            plotly.react.mockClear();
            plotly.relayout.mockClear();
            resizeTo(view, 300);
            await nextFrame();
            await flushPromises();
            expect(plotly.react).toHaveBeenCalledTimes(1);
            expect(lastDrawing().layout).toMatchObject({
                width: 800,
                height: 300,
            });
            expect(plotly.relayout).toHaveBeenCalledWith(chart, {
                "xaxis.range": [5, 15],
                "yaxis.range": [0, 210],
            });
            for (const [, update] of plotly.relayout.mock.calls) {
                expect(update).not.toHaveProperty("xaxis.autorange");
            }
            expect(
                view.find('[data-range="5-15"]').attributes("aria-pressed"),
            ).toBe("true");
            expect(view.find('[data-action="reset"]').exists()).toBe(true);
        });

        it("starts from the full range again when the figure itself changes", async () => {
            const view = await mountObserved();
            await view.find('[data-range="5-15"]').trigger("click");
            await flushPromises();
            Object.assign(view.find(".chart").element, {
                _fullLayout: {
                    xaxis: { range: [5, 15], autorange: false, _length: 400 },
                },
            });
            plotly.relayout.mockClear();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            expect(plotly.react).toHaveBeenCalled();
            expect(
                view.find('[data-range="5-15"]').attributes("aria-pressed"),
            ).toBe("true");
            await view.find('[data-layout="offset"]').trigger("click");
            await flushPromises();
            expect(
                view.find('[data-range="full"]').attributes("aria-pressed"),
            ).toBe("true");
        });

        it("keeps the lens strip, the identifier and the cue in a region of their own, apart from the chart's box", async () => {
            const view = await mountObserved();
            const region = view.find(".lens-region");
            expect(region.exists()).toBe(true);
            expect(region.find(".xrf-strip").exists()).toBe(true);
            expect(region.find(".chart").exists()).toBe(false);
            await view.find('[data-action="identify"]').trigger("click");
            expect(region.find(".identify-hint").exists()).toBe(true);
            emitPlotly(view.find(".chart").element, "plotly_click", {
                points: [{ curveNumber: 0, x: 2.33, y: 10 }],
                event: {},
            });
            await flushPromises();
            expect(region.find('[role="dialog"]').exists()).toBe(true);
        });

        it("reserves the room of what a focus change shows: the selector is always in the toolbar and the note overlays the plot", async () => {
            const view = await mountObserved();
            const selector = view.find(".toolbar .unrelated-mode");
            expect(selector.exists()).toBe(true);
            expect(selector.attributes("inert")).toBeDefined();
            fake.selection.value = [analysisNode(analysisHit(1).id)];
            fake.levels.value = new Map();
            await flushPromises();
            expect(view.find(".toolbar .unrelated-mode").element).toBe(
                selector.element,
            );
            const note = view.find(".isolated");
            expect(note.exists()).toBe(true);
            expect(note.element.parentElement?.classList).toContain(
                "plot-area",
            );
            expect(view.find(".lens-region .isolated").exists()).toBe(false);
        });

        it("ignores the zero box of a folded window and does not draw again when it unfolds at the size it had", async () => {
            const view = await mountObserved();
            plotly.Plots.resize.mockClear();
            plotly.react.mockClear();
            const element = view.find(".chart").element;
            for (const name of ["clientWidth", "clientHeight"]) {
                Object.defineProperty(element, name, {
                    value: 0,
                    configurable: true,
                });
            }
            watcher.callback();
            await nextFrame();
            await flushPromises();
            expect(plotly.Plots.resize).not.toHaveBeenCalled();
            expect(plotly.react).not.toHaveBeenCalled();
            Object.defineProperty(element, "clientWidth", {
                value: 800,
                configurable: true,
            });
            Object.defineProperty(element, "clientHeight", {
                value: 400,
                configurable: true,
            });
            watcher.callback();
            await nextFrame();
            await flushPromises();
            expect(plotly.react).not.toHaveBeenCalled();
        });
    });

    describe("peak identifier", () => {
        /** 2.00 to 2.70 keV in 0.01 steps, flat at 10 counts with one peak of 500 at 2.35. */
        const PEAK = series(
            Array.from({ length: 71 }, (_, i) => 2 + i / 100),
            Array.from({ length: 71 }, (_, i) => (i === 35 ? 500 : 10)),
        );

        async function mountPeak(): Promise<VueWrapper> {
            answer(1, jsonResponse(PEAK));
            const view = await mountWorkshop([curve(0, 1)]);
            await settle();
            return view;
        }

        function toggleButton(view: VueWrapper): DOMWrapper<Element> {
            return view.find('[data-action="identify"]');
        }

        function clickAt(view: VueWrapper, x: number): void {
            emitPlotly(view.find(".chart").element, "plotly_click", {
                points: [{ curveNumber: 0, x, y: 10 }],
                event: {},
            });
        }

        async function identifyAt(view: VueWrapper, x: number): Promise<void> {
            await toggleButton(view).trigger("click");
            clickAt(view, x);
            await flushPromises();
        }

        it("offers « Identify a peak » as a toggle, off at first and only in an XRF window", async () => {
            const view = await mountPeak();
            const button = toggleButton(view);
            expect(button.attributes("aria-pressed")).toBe("false");
            expect(button.attributes("aria-expanded")).toBeUndefined();
            expect(
                view.find(".chart").attributes("data-identifying"),
            ).toBeUndefined();
            await button.trigger("click");
            expect(button.attributes("aria-pressed")).toBe("true");
            expect(
                view.find(".chart").attributes("data-identifying"),
            ).toBeDefined();
        });

        it("leaves the classes Plotly set on the chart alone when the mode toggles", async () => {
            const view = await mountPeak();
            const chart = view.find(".chart").element;
            chart.classList.add("js-plotly-plot");
            await toggleButton(view).trigger("click");
            expect(chart.classList.contains("js-plotly-plot")).toBe(true);
            await toggleButton(view).trigger("click");
            expect(chart.classList.contains("js-plotly-plot")).toBe(true);
        });

        it("stops every drag from zooming while the mode is on, by a relayout, and gives the zoom back when it ends", async () => {
            const view = await mountPeak();
            plotly.react.mockClear();
            plotly.relayout.mockClear();
            await toggleButton(view).trigger("click");
            await flushPromises();
            expect(plotly.relayout).toHaveBeenCalledWith(
                view.find(".chart").element,
                { dragmode: false },
            );
            await toggleButton(view).trigger("click");
            await flushPromises();
            expect(plotly.relayout).toHaveBeenLastCalledWith(
                view.find(".chart").element,
                { dragmode: "zoom" },
            );
            expect(plotly.react).not.toHaveBeenCalled();
        });

        it("identifies once on the click Plotly sends after a press that moved, and not on the release alone", async () => {
            const view = await mountPeak();
            await toggleButton(view).trigger("click");
            const chart = view.find(".chart").element;
            emitPlotly(chart, "plotly_hover", {
                points: [{ curveNumber: 0, x: 2.33, y: 10 }],
                event: { pointerType: "mouse" },
            });
            chart.dispatchEvent(
                new MouseEvent("pointerdown", { clientX: 100, clientY: 100 }),
            );
            chart.dispatchEvent(
                new MouseEvent("pointerup", { clientX: 102, clientY: 160 }),
            );
            await new Promise((resolve) => setTimeout(resolve, 5));
            await flushPromises();
            expect(view.find('[role="dialog"]').exists()).toBe(false);
            clickAt(view, 2.33);
            await flushPromises();
            expect(view.find('[role="dialog"] h3').text()).toContain(
                "2.35 keV",
            );
            expect(fake.toggle).not.toHaveBeenCalled();
        });

        it("keeps the drag off when the chart is drawn again while the mode is on", async () => {
            const view = await mountPeak();
            await toggleButton(view).trigger("click");
            await flushPromises();
            plotly.react.mockClear();
            await view.find('[data-scale="log"]').trigger("click");
            await flushPromises();
            expect(lastDrawing().layout.dragmode).toBe(false);
        });

        it("opens the candidates at the local maximum of the raw counts on a click, and toggles nothing in the focus", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            const dialog = view.find('[role="dialog"]');
            expect(dialog.find("h3").text()).toMatch(
                /^Candidates at 2\.35 keV \(± 0\.\d\d\)$/,
            );
            expect(dialog.find(".checked").text()).toContain("A1");
            expect(dialog.find('li[data-symbol="Pb"]').exists()).toBe(true);
            expect(fake.toggle).not.toHaveBeenCalled();
            const button = toggleButton(view);
            expect(button.attributes("aria-expanded")).toBe("true");
        });

        it("still toggles the focus on a click outside the mode", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            await toggleButton(view).trigger("click");
            expect(view.find('[role="dialog"]').exists()).toBe(false);
            emitPlotly(view.find(".chart").element, "plotly_hover", {
                points: [{ curveNumber: 0, x: 2.33, y: 10 }],
                event: { pointerType: "mouse" },
            });
            clickAt(view, 2.33);
            expect(fake.toggle).toHaveBeenCalledTimes(1);
            expect(fake.toggle).toHaveBeenCalledWith(
                analysisNode(analysisHit(1).id),
            );
        });

        it("identifies, rather than toggling, a press that slips into a zoom box under 20 px", async () => {
            const view = await mountPeak();
            await toggleButton(view).trigger("click");
            const chart = view.find(".chart").element;
            Object.assign(chart, {
                _fullLayout: {
                    xaxis: { range: [2, 2.7], autorange: true, _length: 400 },
                    yaxis: { range: [0, 500], autorange: true, _length: 300 },
                },
            });
            emitPlotly(chart, "plotly_hover", {
                points: [{ curveNumber: 0, x: 2.33, y: 10 }],
                event: { pointerType: "mouse" },
            });
            chart.dispatchEvent(new Event("pointerdown"));
            emitPlotly(chart, "plotly_unhover", { points: [], event: {} });
            emitPlotly(chart, "plotly_relayout", {
                "xaxis.range[0]": 2.33,
                "xaxis.range[1]": 2.331,
                "yaxis.range[0]": 10,
                "yaxis.range[1]": 11,
            });
            await flushPromises();
            expect(view.find('[role="dialog"] h3').text()).toContain(
                "2.35 keV",
            );
            expect(fake.toggle).not.toHaveBeenCalled();
        });

        it("moves one channel with ← and →, and to the energy typed in the field", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            const input = view.find('[role="dialog"] input');
            expect(input.attributes("step")).toBe("0.01");
            await view.find('[data-action="raise"]').trigger("click");
            expect(view.find(".peak-identifier h3").text()).toContain(
                "2.36 keV",
            );
            expect((input.element as HTMLInputElement).value).toBe("2.36");
            await view.find('[data-action="lower"]').trigger("click");
            await view.find('[data-action="lower"]').trigger("click");
            expect(view.find(".peak-identifier h3").text()).toContain(
                "2.34 keV",
            );
            await input.setValue("2.5");
            expect(view.find(".peak-identifier h3").text()).toContain(
                "2.50 keV",
            );
            expect(fake.toggle).not.toHaveBeenCalled();
        });

        it("toggles el:Pb in the focus with « Pin Pb », offered only for an element of the graph", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            expect(
                view.find('li[data-symbol="Pb"] [data-action="pin"]').exists(),
            ).toBe(false);
            fake.nodes.value = new Set([elementNode("Pb")]);
            await flushPromises();
            const pin = view.find('li[data-symbol="Pb"] [data-action="pin"]');
            expect(pin.text()).toBe("Pin Pb");
            await pin.trigger("click");
            expect(fake.toggle).toHaveBeenCalledTimes(1);
            expect(fake.toggle).toHaveBeenCalledWith(elementNode("Pb"));
        });

        it("adds the element to the lens elements with « Show Pb lines », leaving the focus alone", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            const lines = view.find(
                'li[data-symbol="Pb"] [data-action="lines"]',
            );
            expect(lines.text()).toBe("Show Pb lines");
            expect(lines.attributes("aria-pressed")).toBe("false");
            await lines.trigger("click");
            await flushPromises();
            expect(
                view
                    .find('li[data-symbol="Pb"] [data-action="lines"]')
                    .attributes("aria-pressed"),
            ).toBe("true");
            expect(view.find(".xrf-strip li.element").text()).toContain("Pb");
            expect(fake.toggle).not.toHaveBeenCalled();
            expect(fake.selection.value).toEqual([]);
        });

        it("closes on Escape, gives the focus back to the toggle and leaves the selection intact", async () => {
            const view = await mountPeak();
            const held = analysisNode(analysisHit(1).id);
            fake.selection.value = [held];
            fake.slots.value = [held];
            await identifyAt(view, 2.33);
            expect(document.activeElement).toBe(
                view.find('[role="dialog"] input').element,
            );
            await view
                .find('[role="dialog"] input')
                .trigger("keydown", { key: "Escape" });
            await flushPromises();
            expect(view.find('[role="dialog"]').exists()).toBe(false);
            expect(document.activeElement).toBe(toggleButton(view).element);
            expect(
                toggleButton(view).attributes("aria-expanded"),
            ).toBeUndefined();
            expect(fake.selection.value).toEqual([held]);
            expect(fake.toggle).not.toHaveBeenCalled();
        });

        it("leaves Escape outside the panel to the page and takes it on the panel and the toggle", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            expect(document.querySelector(OPEN_POPUP)).toBeNull();
            const onToggle = new KeyboardEvent("keydown", {
                key: "Escape",
                cancelable: true,
                bubbles: true,
            });
            toggleButton(view).element.dispatchEvent(onToggle);
            await flushPromises();
            expect(onToggle.defaultPrevented).toBe(true);
            expect(view.find('[role="dialog"]').exists()).toBe(false);
        });

        it("announces the number of candidates when the identifier opens", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            const count = view.findAll(".peak-identifier .candidate").length;
            expect(count).toBeGreaterThan(0);
            expect(announce).toHaveBeenLastCalledWith(
                expect.stringMatching(/^\d+ candidates? at 2\.35 keV$/),
            );
        });

        it("shows a hint line under the chart while the mode is on and no peak is chosen, and announces it once", async () => {
            const view = await mountPeak();
            expect(view.find(".identify-hint").exists()).toBe(false);
            announce.mockClear();
            await toggleButton(view).trigger("click");
            const hint = view.find(".identify-hint");
            const sentence =
                "Click the top of a peak: the elements with a line at that energy show under the chart.";
            expect(hint.find("p > span").text()).toBe(sentence);
            expect(announce).toHaveBeenCalledWith(sentence);
            clickAt(view, 2.33);
            await flushPromises();
            expect(view.find(".identify-hint").exists()).toBe(false);
            expect(announce).toHaveBeenCalledTimes(2);
        });

        it("offers a help button after the hint that discloses the four rules on a click, and hides them on the next", async () => {
            const view = await mountPeak();
            await toggleButton(view).trigger("click");
            const help = view.find(
                ".identify-hint [data-action='identify-help']",
            );
            expect(help.exists()).toBe(true);
            const named = document.getElementById(
                help.attributes("aria-labelledby") ?? "",
            );
            expect(named?.textContent).toBe("How to identify a peak");
            const rules = view.find(`#${help.attributes("aria-controls")}`);
            expect(help.attributes("aria-expanded")).toBe("false");
            expect(rules.isVisible()).toBe(false);
            await help.trigger("click");
            expect(help.attributes("aria-expanded")).toBe("true");
            expect(rules.isVisible()).toBe(true);
            expect(rules.findAll("li").map((item) => item.text())).toEqual([
                "The click snaps to the nearest peak top.",
                "Each candidate shows the line that falls there and its confirmation lines, present or absent in the spectrum.",
                "← / → move the energy by one channel; « Show the lines » draws every line of an element.",
                "Hints only: the analyst decides. Escape closes the candidates; « Identify a peak » again leaves the mode.",
            ]);
            await help.trigger("click");
            expect(help.attributes("aria-expanded")).toBe("false");
            expect(rules.isVisible()).toBe(false);
        });

        it("keeps the chart where it is: the identifier follows the chart, before the lens strip", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            const html = view.html();
            const at = (marker: string) => html.indexOf(marker);
            expect(at('class="plot-area')).toBeGreaterThan(-1);
            expect(at('class="peak-identifier')).toBeGreaterThan(
                at('class="plot-area'),
            );
            expect(at('class="peak-identifier')).toBeLessThan(
                at('class="xrf-strip'),
            );
        });

        it("marks the identified energy with one dashed line by a shapes update alone, moves it with the arrows and removes it on close", async () => {
            const view = await mountPeak();
            await toggleButton(view).trigger("click");
            plotly.react.mockClear();
            plotly.update.mockClear();
            clickAt(view, 2.33);
            await nextFrame();
            await flushPromises();
            const marked = () =>
                (
                    shapeCalls().at(-1)?.shapes as {
                        x0: number;
                        line: { dash: string };
                        label?: { text: string };
                    }[]
                ).filter((shape) => shape.label?.text.startsWith("⌖"));
            expect(plotly.react).not.toHaveBeenCalled();
            expect(marked()).toHaveLength(1);
            expect(marked()[0].x0).toBeCloseTo(2.35, 2);
            expect(marked()[0].line.dash).toBe("dash");
            expect(marked()[0].label?.text).toBe("⌖ 2.35 keV");

            await view.find('[data-action="raise"]').trigger("click");
            await nextFrame();
            await flushPromises();
            expect(marked()[0].x0).toBeCloseTo(2.36, 2);
            expect(plotly.react).not.toHaveBeenCalled();

            await toggleButton(view).trigger("click");
            await nextFrame();
            await flushPromises();
            expect(marked()).toHaveLength(0);
        });

        it("closes the identifier and leaves the mode with the toggle", async () => {
            const view = await mountPeak();
            await identifyAt(view, 2.33);
            await toggleButton(view).trigger("click");
            expect(view.find('[role="dialog"]').exists()).toBe(false);
            expect(toggleButton(view).attributes("aria-pressed")).toBe("false");
        });
    });
});

describe("XyWorkshop local references", () => {
    const READING: Reading = {
        separator: ",",
        decimalComma: false,
        skipLines: 0,
        xColumn: 0,
        yColumns: [1],
        percent: false,
    };
    const PLAIN = "x,y\n1,2\n2,4\n3,8\n";

    function addReference(y = [2, 4, 8], name = "ref.csv", percent = false) {
        return useLocalReferences(() => WINDOW_ID).add(
            [{ name: "Y", column: 1, x: [1, 2, 3], y }],
            name,
            { ...READING, percent },
        );
    }

    function referenceTraces(): TraceCall[] {
        return lastDrawing().traces.filter(
            (trace) =>
                (trace as unknown as { meta?: { reference?: number } }).meta
                    ?.reference !== undefined,
        );
    }

    /** The panel once its file is read: its text names the file and its table is there. */
    async function panelFor(view: VueWrapper, name: string) {
        const panel = () => view.findComponent({ name: "LocalReferencePanel" });
        await vi.waitFor(() => {
            expect(panel().text()).toContain(name);
            expect(panel().find("table").exists()).toBe(true);
        });
        return panel();
    }

    async function pick(view: VueWrapper, names: string[]): Promise<void> {
        const input = view.find<HTMLInputElement>(".reference-input");
        const files = names.map((name) => new File([PLAIN], name));
        Object.defineProperty(input.element, "files", {
            configurable: true,
            value: files,
        });
        await input.trigger("change");
        await flushPromises();
    }

    let removeDialog: () => void;
    beforeEach(() => {
        removeDialog = installDialog();
        if (!Blob.prototype.arrayBuffer) {
            Blob.prototype.arrayBuffer = function (this: Blob) {
                return new Promise<ArrayBuffer>((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(reader.result as ArrayBuffer);
                    reader.onerror = () => reject(reader.error);
                    reader.readAsArrayBuffer(this);
                });
            };
        }
    });
    afterEach(() => {
        wrapper?.unmount();
        wrapper = null;
        removeDialog();
    });

    it("draws a reference with the window's view", async () => {
        addReference([2, 4, 8]);
        const view = await mountWorkshop([curve(0, 1)]);
        expect(referenceTraces().map((trace) => trace.y)).toEqual([[2, 4, 8]]);
        await view.find("select").setValue("normalize-max");
        await flushPromises();
        expect(referenceTraces().map((trace) => trace.y)).toEqual([
            [0.25, 0.5, 1],
        ]);
    });

    it("restyles the reference's hovertemplate when the hover mode changes, at its own indices", async () => {
        const curves = Array.from({ length: 13 }, (_, index) =>
            curve(index, index + 1),
        );
        addReference();
        const view = await mountWorkshop(curves);
        expect(lastDrawing().layout.hovermode).toBe("closest");
        const drawnTemplate = (
            referenceTraces()[0] as unknown as {
                hovertemplate: string;
            }
        ).hovertemplate;
        plotly.restyle.mockClear();
        await eyeButton(view, curveId(0, 1)).trigger("click");
        await eyeButton(view, curveId(1, 2)).trigger("click");
        await nextFrame();
        await flushPromises();
        const onReference = plotly.restyle.mock.calls.filter((call) =>
            (call[2] as number[] | undefined)?.includes(13),
        );
        expect(onReference).toHaveLength(1);
        const indices = onReference[0][2] as number[];
        expect(indices.every((index) => index >= 13)).toBe(true);
        expect(indices).toHaveLength(referenceTraces().length);
        const [template] = (onReference[0][1] as { hovertemplate: string[] })
            .hovertemplate;
        expect(template).toContain("R1");
        expect(template).not.toBe(drawnTemplate);
        expect(template).not.toContain("<br>");
    });

    it("never restyles a reference on a focus change: Selection indices only, its colour and dash as drawn", async () => {
        addReference();
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        const before = JSON.stringify(
            (referenceTraces()[0] as unknown as { line: unknown }).line,
        );
        plotly.restyle.mockClear();
        await eyeButton(view, curveId(0, 1)).trigger("click");
        fake.selection.value = [analysisNode(analysisHit(1).id)];
        fake.levels.value = new Map([
            [analysisNode(analysisHit(1).id), "self"],
        ]);
        await nextFrame();
        await flushPromises();
        expect(plotly.restyle).toHaveBeenCalled();
        for (const call of plotly.restyle.mock.calls) {
            expect(call[2] as number[]).toEqual([0, 1]);
            expect(
                (call[1] as Record<string, unknown[]>)["line.color"],
            ).toHaveLength(2);
        }
        expect(
            JSON.stringify(
                (referenceTraces()[0] as unknown as { line: unknown }).line,
            ),
        ).toBe(before);
    });

    it("keeps references out of sharedViews", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        const offered = () =>
            view
                .findAll("select option")
                .map((option) => option.attributes("value"));
        const before = offered();
        addReference();
        await flushPromises();
        expect(offered()).toEqual(before);
    });

    it("a click near a reference toggles nothing", async () => {
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        addReference();
        await flushPromises();
        const chart = view.find(".chart").element;
        const reference = { meta: { reference: 1 } };
        const axis = { c2p: (value: number) => value * 10, _offset: 0 };
        emitPlotly(chart, "plotly_click", {
            points: [{ curveNumber: 2, y: 4, yaxis: axis, data: reference }],
            event: {},
        });
        emitPlotly(chart, "plotly_click", {
            points: [
                { curveNumber: 0, y: 30, yaxis: axis, data: {} },
                { curveNumber: 2, y: 4, yaxis: axis, data: reference },
            ],
            event: { clientY: 0 },
        });
        expect(fake.toggle).not.toHaveBeenCalled();
    });

    it("adding a reference keeps the zoom", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        const chart = view.find(".chart").element;
        Object.assign(chart, {
            _fullLayout: {
                xaxis: { range: [1.5, 2.5], autorange: false, _length: 400 },
            },
        });
        emitPlotly(chart, "plotly_relayout", {
            "xaxis.range[0]": 1.5,
            "xaxis.range[1]": 2.5,
        });
        await flushPromises();
        plotly.relayout.mockClear();
        addReference();
        await flushPromises();
        expect(plotly.relayout).toHaveBeenCalledWith(
            expect.any(HTMLElement),
            expect.objectContaining({ "xaxis.range": [1.5, 2.5] }),
        );
        expect(view.find('[data-action="reset"]').exists()).toBe(true);
    });

    it("chartLabel mentions the references", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        expect(view.find(".chart").attributes("aria-label")).not.toContain(
            "reference",
        );
        addReference();
        await flushPromises();
        expect(view.find(".chart").attributes("aria-label")).toContain(
            "With 1 local reference spectrum.",
        );
    });

    it("never widens the window's X range: a reference is cut to the Selection's", async () => {
        useLocalReferences(() => WINDOW_ID).add(
            [{ name: "Y", column: 1, x: [0, 2, 4], y: [0, 2, 4] }],
            "wide.csv",
            READING,
        );
        await mountWorkshop([curve(0, 1)]);
        const [trace] = referenceTraces();
        expect(trace.x).toEqual([1, 2, 3]);
        expect(trace.y).toEqual([1, 2, 3]);
    });

    it("keeps the legend column beside the chart, the references group and the add button in it", async () => {
        addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        const column = view.find(".plot-area > .legend-column");
        expect(column.find(".xy-legend").exists()).toBe(true);
        expect(column.find(".local-reference-legend").exists()).toBe(true);
        expect(column.find('[data-action="add"]').exists()).toBe(true);
    });

    it("adds no status line above the chart for the references", async () => {
        addReference([20, 40, 80], "pct.csv", true);
        const view = await mountWorkshop([curve(0, 1)]);
        expect(view.text()).not.toContain("Local references:");
    });

    it("the Table layout lists references with their ranges", async () => {
        addReference([2, 4, 8], "ref.csv");
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="table"]').trigger("click");
        await flushPromises();
        const rows = view.findAll(".reference-list tbody tr");
        expect(rows).toHaveLength(1);
        expect(rows[0].findAll("th, td").map((cell) => cell.text())).toEqual([
            "R1 · ref",
            "3",
            "1–3",
            "2–8",
        ]);
    });

    it("announces an added and a removed reference", async () => {
        const view = await mountWorkshop([curve(0, 1)]);
        await pick(view, ["a.csv"]);
        await (await panelFor(view, "a.csv"))
            .find('[data-action="add"]')
            .trigger("click");
        await vi.waitFor(() =>
            expect(announce).toHaveBeenCalledWith("R1 added"),
        );
        await view
            .find('.local-reference-legend [data-action="more"]')
            .trigger("click");
        await view.find('[data-action="remove"]').trigger("click");
        await flushPromises();
        expect(announce).toHaveBeenCalledWith("R1 removed");
    });

    it("queues several dropped files, one panel after the other", async () => {
        addReference();
        addReference();
        addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        await pick(view, ["a.csv", "b.csv", "c.csv"]);
        expect(announce).toHaveBeenCalledWith(
            "5 references per window at most",
        );
        await (await panelFor(view, "a.csv"))
            .find('[data-action="add"]')
            .trigger("click");
        await (await panelFor(view, "b.csv"))
            .find('[data-action="add"]')
            .trigger("click");
        await flushPromises();
        expect(
            view.findComponent({ name: "LocalReferencePanel" }).exists(),
        ).toBe(false);
        expect(
            useLocalReferences(() => WINDOW_ID).references.value.map(
                (reference) => reference.name,
            ),
        ).toEqual(["ref", "ref", "ref", "a", "b"]);
    });

    it("Reading… on one reference of a multi-column file replaces it with its own column", async () => {
        const MULTI = "x,a,b,c\n1,10,20,30\n2,11,21,31\n3,12,22,32\n";
        const reading: Reading = {
            ...READING,
            skipLines: 1,
            yColumns: [1, 2, 3],
        };
        const { added } = useLocalReferences(() => WINDOW_ID).add(
            [
                { name: "a", column: 1, x: [1, 2, 3], y: [10, 11, 12] },
                { name: "b", column: 2, x: [1, 2, 3], y: [20, 21, 22] },
                { name: "c", column: 3, x: [1, 2, 3], y: [30, 31, 32] },
            ],
            "multi.csv",
            reading,
        );
        referenceFiles.set(added[1].id, new File([MULTI], "multi.csv"));
        const view = await mountWorkshop([curve(0, 1)]);
        await view
            .find(`[data-reference="${added[1].id}"] [data-action="more"]`)
            .trigger("click");
        await view.find('[data-action="reading"]').trigger("click");
        const panel = await panelFor(view, "multi.csv");
        expect(panel.text()).not.toContain("places left");
        await panel.find('[data-action="add"]').trigger("click");
        await flushPromises();
        const list = useLocalReferences(() => WINDOW_ID).references.value;
        expect(list.map((reference) => reference.y)).toEqual([
            [10, 11, 12],
            [20, 21, 22],
            [30, 31, 32],
        ]);
        expect(list[1].name).toBe("multi · b");
    });

    it("a re-read on another column moves the reference to it and renames it unless renamed", async () => {
        const MULTI = "x,a,b,c\n1,10,20,30\n2,11,21,31\n3,12,22,32\n";
        const reading: Reading = { ...READING, yColumns: [1, 2, 3] };
        const refs = useLocalReferences(() => WINDOW_ID);
        const { added } = refs.add(
            [
                { name: "a", column: 1, x: [1, 2, 3], y: [10, 11, 12] },
                { name: "b", column: 2, x: [1, 2, 3], y: [20, 21, 22] },
                { name: "c", column: 3, x: [1, 2, 3], y: [30, 31, 32] },
            ],
            "multi.csv",
            reading,
        );
        refs.rename(added[2].id, "My own");
        const series = (column: number, y: number[]) => ({
            name: ["", "a", "b", "c"][column],
            column,
            x: [1, 2, 3],
            y,
        });
        refs.replace(added[1].id, series(3, [30, 31, 32]), reading);
        refs.replace(added[2].id, series(1, [10, 11, 12]), reading);
        const list = refs.references.value;
        expect(list[1]).toMatchObject({ column: 3, name: "multi · c" });
        expect(list[2]).toMatchObject({ column: 1, name: "My own" });
        expect(MULTI).toBeTruthy();
    });

    it("reads Reading… with the stored separator even when the sniff sees one column", async () => {
        const SEMI = "x;a;b\n1;10;20\n2;11;21\n3;12;22\n";
        const refs = useLocalReferences(() => WINDOW_ID);
        const { added } = refs.add(
            [{ name: "b", column: 2, x: [1, 2, 3], y: [20, 21, 22] }],
            "semi.csv",
            { ...READING, separator: ";", skipLines: 1, yColumns: [2] },
        );
        referenceFiles.set(added[0].id, new File([SEMI], "semi.csv"));
        const view = await mountWorkshop([curve(0, 1)]);
        await view
            .find(`[data-reference="${added[0].id}"] [data-action="more"]`)
            .trigger("click");
        await view.find('[data-action="reading"]').trigger("click");
        const panel = await panelFor(view, "semi.csv");
        expect(panel.find('[data-action="add"]').text()).toBe("Update R1");
        await panel.find('[data-action="add"]').trigger("click");
        await flushPromises();
        expect(refs.references.value[0].y).toEqual([20, 21, 22]);
    });

    it("shows the refusal in the open panel, then in the legend, until the next add", async () => {
        addReference();
        addReference();
        addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        await pick(view, ["a.csv", "b.csv", "c.csv"]);
        const panel = await panelFor(view, "a.csv");
        expect(panel.find(".refused").text()).toBe(
            "1 file not added: 5 references per window at most",
        );
        await panel.find('[data-action="cancel"]').trigger("click");
        await (await panelFor(view, "b.csv"))
            .find('[data-action="cancel"]')
            .trigger("click");
        await flushPromises();
        expect(view.find(".local-reference-legend .notice").text()).toContain(
            "1 file not added",
        );
        await view
            .find('.local-reference-legend [data-action="more"]')
            .trigger("click");
        await view.find('[data-action="remove"]').trigger("click");
        await flushPromises();
        expect(view.find(".local-reference-legend .notice").exists()).toBe(
            false,
        );
    });

    it("shows the refusal in the legend when no panel opens", async () => {
        for (let n = 0; n < 5; n += 1) addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        await pick(view, ["a.csv", "b.csv"]);
        expect(view.find(".local-reference-legend .notice").text()).toBe(
            "2 files not added: 5 references per window at most",
        );
    });

    it("queues files dropped during a re-read after it, never losing them", async () => {
        const { added } = addReference([2, 4, 8], "one.csv");
        referenceFiles.set(added[0].id, new File([PLAIN], "one.csv"));
        const view = await mountWorkshop([curve(0, 1)]);
        await view
            .find(`[data-reference="${added[0].id}"] [data-action="more"]`)
            .trigger("click");
        await view.find('[data-action="reading"]').trigger("click");
        await pick(view, ["next.csv"]);
        await (await panelFor(view, "one.csv"))
            .find('[data-action="add"]')
            .trigger("click");
        await (await panelFor(view, "next.csv"))
            .find('[data-action="add"]')
            .trigger("click");
        await flushPromises();
        expect(
            useLocalReferences(() => WINDOW_ID).references.value.map(
                (reference) => reference.name,
            ),
        ).toEqual(["one", "next"]);
    });

    it("marks the references in the PNG export with their group", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const [figure] = plotly.toImage.mock.calls[0] as unknown as [
            {
                data: {
                    meta?: { reference?: number };
                    legendgrouptitle?: { text: string };
                }[];
            },
        ];
        const trace = figure.data.find(
            (one) => one.meta?.reference !== undefined,
        );
        expect(trace?.legendgrouptitle?.text).toBe(
            "Your references · local, outside ManuSpectrum",
        );
    });

    function captureCsv(): Blob[] {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        const blobs: Blob[] = [];
        Object.assign(URL, {
            createObjectURL: (blob: Blob) => {
                blobs.push(blob);
                return "blob:csv";
            },
            revokeObjectURL: () => undefined,
        });
        return blobs;
    }

    it("still writes the processing sentences as # notes in the CSV", async () => {
        const blobs = captureCsv();
        answer(1, jsonResponse({ ...SERIES, processing: "supplied" }));
        answer(2, jsonResponse({ ...SERIES, processing: "computed" }));
        const view = await mountWorkshop([curve(0, 1), curve(1, 2)]);
        await view.find('[data-action="csv"]').trigger("click");
        const lines = (await readBlob(blobs[0])).split("\r\n");
        expect(
            lines.some(
                (l) =>
                    l.startsWith("# ") &&
                    l.includes(
                        `A2 · S2.csv — Data calibrated by ManuSpectrum: reflectance R = (S − D) / (W − D), the sample signal (S) corrected for the dark signal (D, 0 when the file gives none) and referenced to the white standard (W).`,
                    ),
            ),
        ).toBe(true);
        expect(
            lines.some(
                (l) =>
                    l.startsWith("# ") &&
                    l.includes(
                        `A1 · S1.csv — Values as deposited in the file, not processed by ManuSpectrum.`,
                    ),
            ),
        ).toBe(true);
    });

    function subtitleOf(): string {
        const [figure] = plotly.toImage.mock.calls[0] as unknown as [
            { layout: { title: { subtitle: { text: string } } } },
        ];
        return figure.layout.title.subtitle.text;
    }

    it("the PNG carries the references in their own legend group and a source line naming them", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        addReference([2, 4, 8], "cobalt blue");
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const [figure] = plotly.toImage.mock.calls[0] as unknown as [
            { data: { legendgroup?: string }[] },
        ];
        expect(
            figure.data.some((trace) => trace.legendgroup === "references"),
        ).toBe(true);
        expect(subtitleOf()).toContain(
            "Local references: R1 cobalt blue \u2014 supplied by the user, not from ManuSpectrum",
        );
    });

    it("escapes a hostile reference name in the PNG source line", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        addReference([2, 4, 8], "<img src=x onerror=alert(1)> %{x}");
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const text = subtitleOf();
        expect(text).not.toContain("<img");
        expect(text).toContain("&lt;img src=x onerror=alert(1)&gt; %&#123;x}");
    });

    it("the CSV holds one pair of columns per reference and a # line saying they are local", async () => {
        const blobs = captureCsv();
        addReference([2, 4, 8], "cobalt");
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="csv"]').trigger("click");
        const lines = (await readBlob(blobs[0])).split("\r\n");
        expect(lines).toContain(
            "# Local references: R1 cobalt, supplied by the user, not from ManuSpectrum",
        );
        const header = lines.find((line) => line.includes("R1 \u00b7"));
        expect(header?.split(",").length).toBe(4);
        expect(header).toContain("R1 \u00b7 cobalt \u00b7 ");
    });

    it("writes the reference values as drawn, after the curves, with empty cells under a shorter series", async () => {
        const blobs = captureCsv();
        const store = useLocalReferences(() => WINDOW_ID);
        store.add(
            [
                {
                    name: "Y",
                    column: 1,
                    x: [0, 1, 2, 3, 4],
                    y: [1, 2, 4, 8, 16],
                },
            ],
            "long",
            { ...READING },
        );
        store.add([{ name: "Y", column: 1, x: [1, 2], y: [5, 10] }], "short", {
            ...READING,
        });
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-layout="offset"]').trigger("click");
        await view.find("select").setValue("normalize-max");
        await view.find('[data-action="csv"]').trigger("click");
        const lines = (await readBlob(blobs[0])).split("\r\n");
        const at = lines.findIndex((line) => line.includes("R1 \u00b7"));
        expect(
            lines[at].split(",").map((cell) => cell.split(" \u00b7 ")[0]),
        ).toEqual(["A1", "A1", "R1", "R1", "R2", "R2"]);
        expect(lines.slice(at + 1, at + 4)).toEqual([
            `1,${1 / 3},1,0.125,1,0.5`,
            `2,1,2,0.25,2,1`,
            `3,${2 / 3},3,0.5,,`,
        ]);
    });

    it("neutralises a formula in a reference name in the # line and the header", async () => {
        const blobs = captureCsv();
        addReference([2, 4, 8], "x,=cmd()");
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="csv"]').trigger("click");
        const lines = (await readBlob(blobs[0])).split("\r\n");
        const note = lines.find((line) => line.startsWith("# Local"));
        expect(note).toContain("R1 x,'=cmd()");
        expect(note).not.toMatch(/[,;]\s*=/);
        const header = lines.find((line) => line.includes("R1 \u00b7"));
        expect(header).not.toMatch(/(^|[,;])\s*[=+\-@]/);
    });

    it("a hidden reference is left out of both", async () => {
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
            () => undefined,
        );
        const blobs: Blob[] = [];
        Object.assign(URL, {
            createObjectURL: (blob: Blob) => {
                blobs.push(blob);
                return "blob:csv";
            },
            revokeObjectURL: () => undefined,
        });
        const [one] = addReference([2, 4, 8], "hidden one").added;
        useLocalReferences(() => WINDOW_ID).toggle(one.id);
        const view = await mountWorkshop([curve(0, 1)]);
        await view.find('[data-action="csv"]').trigger("click");
        expect(await readBlob(blobs[0])).not.toContain("hidden one");
        await view.find('[data-action="png"]').trigger("click");
        await flushPromises();
        const [figure] = plotly.toImage.mock.calls[0] as unknown as [
            { layout: { title: { subtitle: { text: string } } } },
        ];
        expect(figure.layout.title.subtitle.text).not.toContain(
            "Local references",
        );
    });

    it("refuses files beyond 5 references", async () => {
        for (let n = 0; n < 5; n += 1) addReference();
        const view = await mountWorkshop([curve(0, 1)]);
        await pick(view, ["a.csv", "b.csv"]);
        expect(announce).toHaveBeenCalledWith(
            "5 references per window at most",
        );
        expect(
            view.findComponent({ name: "LocalReferencePanel" }).exists(),
        ).toBe(false);
    });
});
