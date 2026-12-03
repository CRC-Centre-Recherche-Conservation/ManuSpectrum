import { flushPromises, mount } from "@vue/test-utils";
import L from "leaflet";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import FolioMap from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioMap.vue";
import folioMapSource from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioMap.vue?raw";

import { handleClearance } from "@/manuspectrum/pages/AnalysisExplorer/folio/adjust-layer.ts";
import { shapeCentre } from "@/manuspectrum/pages/AnalysisExplorer/folio/geometry.ts";
import { techniqueStyles } from "@/manuspectrum/pages/AnalysisExplorer/folio/techniques.ts";
import {
    annotation,
    characterization,
    documentComponent,
    documentPayload,
    label,
    sample,
    technique,
    uuid,
    valueRef,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/fixtures.ts";
import { jsonResponse } from "@/manuspectrum/pages/AnalysisExplorer/testing/responses.ts";
import {
    sizedContainer,
    stubIiifLayer,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/leaflet.ts";

vi.hoisted(() => {
    // jsdom's SVG has no createSVGRect: without it Leaflet has no path renderer.
    (
        SVGSVGElement.prototype as unknown as { createSVGRect: () => object }
    ).createSVGRect = () => ({});
});
vi.mock("leaflet-iiif", () => ({}));
vi.mock("utils/leaflet-stack", async () => {
    const actual = await vi.importActual<{
        stackSmallestOnTop: (
            map: unknown,
            schedule?: (run: () => void) => void,
        ) => void;
    }>("utils/leaflet-stack");
    return {
        stackSmallestOnTop: (map: unknown) =>
            actual.stackSmallestOnTop(map, (run) => queueMicrotask(run)),
    };
});

import type { Box } from "@/manuspectrum/pages/AnalysisExplorer/folio/registration.ts";

const LAYERS = { points: true, zones: true, characterizations: true };

function canvasWithImage() {
    const canvas = documentPayload().canvases[0];
    return {
        ...canvas,
        image: {
            service: "https://iiif.example/image/f12r",
            url: null,
            width: 4000,
            height: 6000,
        },
    };
}

function canvasFrom(service: string) {
    return {
        ...canvasWithImage(),
        id: `${service}/canvas`,
        image: { service, url: null, width: 4000, height: 6000 },
    };
}

function infoJson(service: string) {
    return {
        "@context": "http://iiif.io/api/image/2/context.json",
        "@id": service,
        width: 4000,
        height: 6000,
        profile: ["http://iiif.io/api/image/2/level1.json"],
        tiles: [{ width: 256, scaleFactors: [1, 2, 4, 8, 16] }],
    };
}

let realIiifFactory: typeof L.tileLayer.iiif | null = null;

/** The real leaflet-iiif 3.0.0 over a `fetch` that answers each info.json as `answer` says. */
async function realIiif(
    answer: (url: string) => Promise<Response>,
): Promise<ReturnType<typeof vi.fn>> {
    vi.stubGlobal("fetch", vi.fn(answer));
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    if (!realIiifFactory) {
        await vi.importActual("leaflet-iiif");
        realIiifFactory = L.tileLayer.iiif;
    }
    const real = realIiifFactory;
    const factory = vi.fn((...args: Parameters<typeof real>) => real(...args));
    L.tileLayer.iiif = factory as unknown as typeof real;
    return factory;
}

function pageLayers(wrapper: { element: Element }): number {
    return wrapper.element.querySelectorAll(".leaflet-tile-pane .leaflet-layer")
        .length;
}

function mountFolio(props: Record<string, unknown> = {}) {
    const annotations = [
        annotation(1),
        annotation(2, { shape: { type: "point", x: 3000, y: 3000 } }),
    ];
    return mount(FolioMap, {
        attachTo: sizedContainer(),
        props: {
            canvas: canvasWithImage(),
            annotations,
            characterizations: [],
            styles: techniqueStyles(
                annotations.map((entry) => entry.technique),
                label("Analysis"),
            ),
            focus: null,
            slots: new Map<string, string[]>(),
            lit: null,
            dimmedMaterials: new Set<string>(),
            layers: LAYERS,
            view: "analyses",
            samples: [],
            ...props,
        },
    });
}

let iiif: ReturnType<typeof stubIiifLayer>;
let sideBySide: ReturnType<typeof vi.fn>;

beforeEach(() => {
    iiif = stubIiifLayer();
    sideBySide = vi.fn(() => ({
        addTo: vi.fn().mockReturnThis(),
        on: vi.fn().mockReturnThis(),
        remove: vi.fn(),
        setRightLayers: vi.fn().mockReturnThis(),
        _range: document.createElement("input"),
    }));
    L.control.sideBySide = sideBySide as unknown as typeof L.control.sideBySide;
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe("FolioMap", () => {
    it("lays the page from its IIIF image service", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        expect(iiif).toHaveBeenCalledWith(
            "https://iiif.example/image/f12r/info.json",
            expect.objectContaining({ fitBounds: true }),
        );
        wrapper.unmount();
    });

    it("draws one marker per analysis with its technique code and A-label", async () => {
        const wrapper = mountFolio({ slots: new Map([[uuid(101), ["A3"]]]) });
        await flushPromises();
        const markers = wrapper.findAll("[data-target]");
        expect(markers).toHaveLength(2);
        expect(markers[0].text()).toContain("X");
        expect(wrapper.find(`#folio-marker-${uuid(101)}`).text()).toContain(
            "A3",
        );
        wrapper.unmount();
    });

    it("moves between markers with the arrow keys from a single tab stop", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        const stops = wrapper
            .findAll("[data-target]")
            .filter((marker) => marker.attributes("tabindex") === "0");
        expect(stops).toHaveLength(1);
        await stops[0].trigger("keydown", { key: "ArrowRight" });
        const next = wrapper
            .findAll("[data-target]")
            .find((marker) => marker.attributes("tabindex") === "0")!;
        expect(next.attributes("data-target")).not.toBe(
            stops[0].attributes("data-target"),
        );
        expect(document.activeElement).toBe(next.element);
        await next.trigger("keydown", { key: "Enter" });
        expect(wrapper.emitted("select")?.[0]).toEqual([
            { kind: "analysis", id: next.attributes("data-target") },
        ]);
        wrapper.unmount();
    });

    it("gives the keyboard focus back to the marker of an analysis", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        (
            wrapper.vm as unknown as { focusTarget: (id: string) => void }
        ).focusTarget(uuid(102));
        const marker = wrapper.find(`#folio-marker-${uuid(102)}`);
        expect(document.activeElement).toBe(marker.element);
        expect(marker.attributes("tabindex")).toBe("0");
        wrapper.unmount();
    });

    it("focuses a marker without scrolling the page and pans it inside the viewer", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        const focus = vi.spyOn(HTMLElement.prototype, "focus");
        const panBy = vi.spyOn(L.Map.prototype, "panBy");
        (
            wrapper.vm as unknown as { focusTarget: (id: string) => void }
        ).focusTarget(uuid(102));
        expect(focus).toHaveBeenCalledWith({ preventScroll: true });
        expect(panBy).toHaveBeenCalled();
        focus.mockRestore();
        panBy.mockRestore();
        wrapper.unmount();
    });

    it("gives the keyboard focus to its tab stop on request", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        (wrapper.vm as unknown as { focusCurrent: () => void }).focusCurrent();
        const stop = wrapper
            .findAll("[data-target]")
            .find((marker) => marker.attributes("tabindex") === "0")!;
        expect(document.activeElement).toBe(stop.element);
        wrapper.unmount();
    });

    it("names its zoom buttons inside the viewer and writes its caption", async () => {
        const wrapper = mountFolio({ caption: "Ms 59 · f. 1v · page 1 / 2" });
        await flushPromises();
        expect(
            wrapper
                .findAll(".controls button")
                .map((button) => button.attributes("aria-label")),
        ).toEqual(["Zoom in", "Zoom out", "Whole page"]);
        expect(wrapper.find(".caption").text()).toBe(
            "Ms 59 · f. 1v · page 1 / 2",
        );
        wrapper.unmount();
    });

    it("dims the analyses the filters drop and lights the evidence of an open identified material", async () => {
        const annotations = [
            annotation(1, { match: false }),
            annotation(2, { shape: { type: "point", x: 3000, y: 3000 } }),
        ];
        const wrapper = mountFolio({ annotations, lit: new Set([uuid(102)]) });
        await flushPromises();
        expect(wrapper.find(`#folio-marker-${uuid(101)}`).classes()).toContain(
            "is-dimmed",
        );
        expect(wrapper.find(`#folio-marker-${uuid(102)}`).classes()).toContain(
            "is-lit",
        );
        wrapper.unmount();
    });

    it("names a marker after the text it shows: its code, then its Selection slots, before the rest", async () => {
        const entries = [
            annotation(1, {
                technique: technique(
                    "http://example.org/ftir",
                    "Fourier-transform infrared spectroscopy",
                    2,
                    "ftir",
                    "FTIR",
                ),
            }),
        ];
        const wrapper = mountFolio({
            annotations: entries,
            styles: techniqueStyles(
                entries.map((entry) => entry.technique),
                label("Analysis"),
            ),
            slots: new Map([[uuid(101), ["A3", "A4"]]]),
        });
        await flushPromises();
        const marker = wrapper.find(`#folio-marker-${uuid(101)}`);
        expect(marker.get(".code").text()).toBe("FTIR");
        expect(marker.get(".slot").text()).toBe("A3 A4");
        expect(marker.attributes("aria-label")).toBe(
            "FTIR A3 A4, MS1_f12_XRF_01, Fourier-transform infrared spectroscopy, in the Selection as A3, A4",
        );
        wrapper.unmount();
    });

    it("does not repeat a code the name already carries", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        const name =
            wrapper
                .find(`#folio-marker-${uuid(101)}`)
                .attributes("aria-label") ?? "";
        expect(name).toBe("MS1_f12_XRF_01, XRF");
        wrapper.unmount();
    });

    it("writes the marker code in ink, which reads on every technique hue", () => {
        const rule =
            /\.folio-marker\) \{[^}]*\}/.exec(folioMapSource)?.[0] ?? "";
        expect(rule).toMatch(/color:\s*var\(--ink\)/);
    });

    it("marks a draft analysis", async () => {
        const wrapper = mountFolio({
            annotations: [annotation(1, { unpublished: true })],
        });
        await flushPromises();
        expect(
            wrapper.find(`#folio-marker-${uuid(101)}`).attributes("aria-label"),
        ).toContain("Draft");
        wrapper.unmount();
    });

    it("hides the point markers when the points layer is off", async () => {
        const wrapper = mountFolio({ layers: { ...LAYERS, points: false } });
        await flushPromises();
        expect(wrapper.findAll("[data-target]")).toHaveLength(0);
        wrapper.unmount();
    });

    it("frames an imaging zone and keeps a marker at its centre", async () => {
        const zone = annotation(3, {
            dataKind: "chemical-imaging",
            shape: { type: "rect", x: 100, y: 100, w: 800, h: 400 },
        });
        const wrapper = mountFolio({ annotations: [zone] });
        await flushPromises();
        expect(wrapper.findAll("path.folio-frame")).toHaveLength(1);
        expect(wrapper.find(`#folio-marker-${uuid(103)}`).exists()).toBe(true);
        wrapper.unmount();
    });

    it("opens an identified material on a click of its zone", async () => {
        const summary = characterization(1, {
            zone: {
                canvas: "https://iiif.example/c1",
                unit: null,
                shape: { type: "rect", x: 10, y: 10, w: 300, h: 300 },
                source: "own",
            },
        });
        const wrapper = mountFolio({
            characterizations: [summary],
            view: "characterizations",
        });
        await flushPromises();
        const zone = wrapper.find("path.folio-material");
        expect(zone.exists()).toBe(true);
        expect(zone.attributes("fill-opacity")).toBe("0");
        expect(zone.attributes("fill")).not.toBe("none");
        await zone.trigger("click");
        expect(wrapper.emitted("select")?.at(-1)).toEqual([
            { kind: "characterization", id: summary.id },
        ]);
        wrapper.unmount();
    });

    describe("views", () => {
        const material = () =>
            characterization(1, {
                zone: {
                    canvas: "https://iiif.example/c1",
                    unit: null,
                    shape: { type: "rect", x: 10, y: 10, w: 300, h: 300 },
                    source: "own",
                },
            });
        const samples = () => [
            sample(1),
            sample(2, {
                zone: {
                    canvas: "https://iiif.example/c1",
                    unit: null,
                    shape: { type: "point", x: 2000, y: 1000 },
                },
            }),
        ];

        it("draws only the analyses in the analyses view", async () => {
            const wrapper = mountFolio({
                characterizations: [material()],
                samples: samples(),
            });
            await flushPromises();
            expect(
                wrapper
                    .findAll("[data-target]")
                    .map((marker) => marker.attributes("data-target")),
            ).toEqual(expect.arrayContaining([uuid(101), uuid(102)]));
            expect(wrapper.findAll("[data-target]")).toHaveLength(2);
            expect(wrapper.find("path.folio-material").exists()).toBe(false);
            expect(wrapper.find(".folio-sample").exists()).toBe(false);
            wrapper.unmount();
        });

        it("draws only the identified materials in the materials view", async () => {
            const wrapper = mountFolio({
                characterizations: [material()],
                samples: samples(),
                view: "characterizations",
            });
            await flushPromises();
            expect(wrapper.findAll("path.folio-material")).toHaveLength(1);
            expect(
                wrapper
                    .findAll("[data-target]")
                    .map((tag) => tag.attributes("data-target")),
            ).toEqual([`material:${material().id}`]);
            wrapper.unmount();
        });

        it("draws the evidence analyses of an open identified material, lit", async () => {
            const wrapper = mountFolio({
                characterizations: [material()],
                view: "characterizations",
                lit: new Set([uuid(102)]),
            });
            await flushPromises();
            const markers = wrapper.findAll(".folio-marker");
            expect(markers.map((m) => m.attributes("data-target"))).toEqual([
                uuid(102),
            ]);
            expect(markers[0].classes()).toContain("is-lit");
            expect(wrapper.findAll("path.folio-material")).toHaveLength(1);
            wrapper.unmount();
        });

        it("draws the samples as square pastilles with the outline of their zone", async () => {
            const wrapper = mountFolio({
                characterizations: [material()],
                samples: samples(),
                view: "samples",
            });
            await flushPromises();
            const markers = wrapper.findAll("[data-target]");
            expect(
                markers.map((m) => m.attributes("data-target")).sort(),
            ).toEqual([`sample:${uuid(601)}`, `sample:${uuid(602)}`]);
            expect(markers.every((m) => m.classes("folio-sample"))).toBe(true);
            expect(wrapper.findAll("path.folio-sample-zone")).toHaveLength(1);
            expect(wrapper.find("path.folio-material").exists()).toBe(false);
            expect(
                markers.filter((m) => m.attributes("tabindex") === "0"),
            ).toHaveLength(1);
            wrapper.unmount();
        });

        it("opens a sample from its marker on Enter", async () => {
            const wrapper = mountFolio({ samples: samples(), view: "samples" });
            await flushPromises();
            const marker = wrapper.find(`[data-target="sample:${uuid(602)}"]`);
            expect(marker.attributes("aria-label")).toContain("Sample 2");
            await marker.trigger("keydown", { key: "Enter" });
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "sample", id: uuid(602) },
            ]);
            wrapper.unmount();
        });
    });

    describe("component outlines", () => {
        const zone = documentComponent(1).zones[0];
        function outlined() {
            return [
                documentComponent(1, {
                    zones: [zone, { ...zone, feature: uuid(960) }],
                }),
                documentComponent(2, {
                    zones: [
                        {
                            ...zone,
                            shape: { type: "point" as const, x: 5, y: 5 },
                        },
                    ],
                }),
                documentComponent(3, { zones: [] }),
            ];
        }

        it("draws a dashed outline per area zone of the components, none for a point or a component without a zone", async () => {
            const wrapper = mountFolio({ components: outlined() });
            await flushPromises();
            expect(wrapper.findAll("path.folio-component-zone")).toHaveLength(
                2,
            );
            expect(
                wrapper
                    .get("path.folio-component-zone")
                    .attributes("stroke-dasharray"),
            ).toBeDefined();
            wrapper.unmount();
        });

        it("opens the component on a click of its outline", async () => {
            const wrapper = mountFolio({ components: outlined() });
            await flushPromises();
            await wrapper.get("path.folio-component-zone").trigger("click");
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "component", id: uuid(701) },
            ]);
            wrapper.unmount();
        });

        it("shows the name of a component as text in its tooltip, never as markup", async () => {
            const markup = '<img src="x" class="injected">';
            const wrapper = mountFolio({
                components: [
                    documentComponent(1, {
                        name: label(markup),
                        zones: [documentComponent(1).zones[0]],
                    }),
                ],
            });
            await flushPromises();
            await wrapper.get("path.folio-component-zone").trigger("mouseover");
            const tooltip = wrapper.get(".leaflet-tooltip");
            expect(tooltip.text()).toBe(markup);
            expect(wrapper.find("img.injected").exists()).toBe(false);
            wrapper.unmount();
        });

        it("leaves the keyboard to the list: its outline is no button and is hidden from assistive technology", async () => {
            const wrapper = mountFolio({ components: outlined() });
            await flushPromises();
            const outline = wrapper.get("path.folio-component-zone");
            expect(outline.attributes("role")).toBeUndefined();
            expect(outline.attributes("tabindex")).toBeUndefined();
            expect(outline.attributes("aria-hidden")).toBe("true");
            wrapper.unmount();
        });

        it("draws no outline, and so offers no click, when the zones layer is off", async () => {
            const wrapper = mountFolio({
                components: outlined(),
                layers: { ...LAYERS, zones: false },
            });
            await flushPromises();
            expect(wrapper.find("path.folio-component-zone").exists()).toBe(
                false,
            );
            await wrapper.setProps({ layers: LAYERS });
            expect(wrapper.findAll("path.folio-component-zone")).toHaveLength(
                2,
            );
            wrapper.unmount();
        });

        it("keeps its outlines and map when the focus moves to a component", async () => {
            const wrapper = mountFolio({ components: outlined() });
            await flushPromises();
            const before = wrapper.findAll("path.folio-component-zone");
            const created = vi.spyOn(L, "map");
            const drawn = vi.spyOn(L, "geoJSON");
            await wrapper.setProps({
                focus: { kind: "component", id: uuid(701) },
            });
            await flushPromises();
            const after = wrapper.findAll("path.folio-component-zone");
            expect(after).toHaveLength(2);
            expect(after[0].element).toBe(before[0].element);
            expect(created).not.toHaveBeenCalled();
            expect(drawn).not.toHaveBeenCalled();
            wrapper.unmount();
        });
    });

    it("names the tag of an identified material as text, never as markup", async () => {
        const markup = '<img src="x" class="injected">';
        const summary = characterization(1, {
            materials: [
                {
                    value: valueRef("http://example.org/m", markup),
                    confidence: null,
                    proportion: null,
                },
            ],
            zone: {
                canvas: "https://iiif.example/c1",
                unit: null,
                shape: { type: "rect", x: 10, y: 10, w: 300, h: 300 },
                source: "own",
            },
        });
        const wrapper = mountFolio({
            characterizations: [summary],
            view: "characterizations",
        });
        await flushPromises();
        const tag = wrapper.find(".folio-tag");
        expect(tag.find(".name").text()).toBe(markup);
        expect(tag.attributes("aria-label")).toBe(
            `${markup}, identified material`,
        );
        expect(wrapper.find("img.injected").exists()).toBe(false);
        wrapper.unmount();
    });

    describe("identified materials", () => {
        const ZONE = {
            canvas: "https://iiif.example/c1",
            unit: null,
            source: "own",
        } as const;
        const first = () =>
            characterization(1, {
                zone: {
                    ...ZONE,
                    shape: { type: "rect", x: 10, y: 10, w: 3000, h: 3000 },
                },
            });
        const second = () =>
            characterization(2, {
                materials: [
                    {
                        value: valueRef("http://example.org/lapis", "Lapis"),
                        confidence: null,
                        proportion: null,
                    },
                ],
                zone: {
                    ...ZONE,
                    shape: { type: "rect", x: 500, y: 600, w: 300, h: 300 },
                },
            });
        const FIRST = uuid(501);
        const SECOND = uuid(502);

        function mountMaterials(props: Record<string, unknown> = {}) {
            return mountFolio({
                characterizations: [first(), second()],
                view: "characterizations",
                ...props,
            });
        }

        const zoneOf = (wrapper: ReturnType<typeof mountMaterials>) =>
            wrapper.findAll("path.folio-material");
        const tagOf = (
            wrapper: ReturnType<typeof mountMaterials>,
            id: string,
        ) => wrapper.find(`[data-target="material:${id}"]`);

        it("puts a tag on each material, named by its text and anchored beside its zone", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const tags = wrapper.findAll(".folio-tag");
            expect(tags.map((tag) => tag.find(".name").text())).toEqual([
                "Vermilion",
                "Lapis",
            ]);
            expect(tags[0].attributes("role")).toBe("button");
            expect(tags[0].attributes("aria-label")).toBe(
                "Vermilion, identified material",
            );
            expect(tags[0].find(".name").attributes("lang")).toBe(
                label("x").lang || undefined,
            );
            wrapper.unmount();
        });

        it("names a draft material as such", async () => {
            const wrapper = mountMaterials({
                characterizations: [{ ...first(), unpublished: true }],
            });
            await flushPromises();
            const tag = wrapper.find(".folio-tag");
            expect(tag.attributes("aria-label")).toBe(
                "Vermilion, identified material, Draft",
            );
            expect(tag.find(".draft").attributes("aria-hidden")).toBe("true");
            wrapper.unmount();
        });

        it("falls back to the record name for a material without material labels", async () => {
            const wrapper = mountMaterials({
                characterizations: [{ ...first(), materials: [] }],
            });
            await flushPromises();
            expect(wrapper.find(".folio-tag .name").text()).toBe(
                "Characterization 1",
            );
            wrapper.unmount();
        });

        it("sets the swatch of the first colour that has one, an outlined square without any", async () => {
            const colours = [
                { ...valueRef("http://example.org/a", "A"), swatch: null },
                { ...valueRef("http://example.org/b", "B"), swatch: "#cc0000" },
                { ...valueRef("http://example.org/c", "C"), swatch: "#00cc00" },
            ];
            const wrapper = mountMaterials({
                characterizations: [
                    { ...first(), colours },
                    { ...second(), colours: colours.slice(0, 1) },
                ],
            });
            await flushPromises();
            const [coloured, plain] = wrapper.findAll(".folio-tag .swatch");
            expect(
                (coloured.element as HTMLElement).style.getPropertyValue(
                    "--swatch",
                ),
            ).toBe("#cc0000");
            expect(coloured.classes()).not.toContain("is-none");
            expect(plain.classes()).toContain("is-none");
            expect(coloured.attributes("aria-hidden")).toBe("true");
            wrapper.unmount();
        });

        it("opens a material on a click of its tag and on Enter or Space", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await tagOf(wrapper, SECOND).trigger("click");
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "characterization", id: SECOND },
            ]);
            await tagOf(wrapper, FIRST).trigger("keydown", { key: "Enter" });
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "characterization", id: FIRST },
            ]);
            await tagOf(wrapper, SECOND).trigger("keydown", { key: " " });
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "characterization", id: SECOND },
            ]);
            wrapper.unmount();
        });

        it("opens the material of the zone that is clicked", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await zoneOf(wrapper)[1].trigger("click");
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "characterization", id: SECOND },
            ]);
            wrapper.unmount();
        });

        it("draws a quiet zone: no hatch, no permanent label, a surface that still answers the pointer", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            expect(wrapper.find(".folio-material-label").exists()).toBe(false);
            expect(wrapper.find(".leaflet-tooltip").exists()).toBe(false);
            expect(wrapper.find("pattern").exists()).toBe(false);
            expect(wrapper.find("#ms-folio-hatch").exists()).toBe(false);
            for (const zone of zoneOf(wrapper)) {
                expect(zone.attributes("fill-opacity")).toBe("0");
                expect(zone.classes()).toContain("leaflet-interactive");
                expect(zone.attributes("stroke-width")).toBe("1.5");
            }
            wrapper.unmount();
        });

        it("keeps tags out of the marker group and puts them in the page's tab order", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const tags = wrapper.findAll(".folio-tag");
            expect(tags).toHaveLength(2);
            expect(
                tags.filter((tag) => tag.attributes("tabindex") === "0"),
            ).toHaveLength(1);
            expect(wrapper.find(".folio-cluster").exists()).toBe(false);
            wrapper.unmount();
        });

        it("moves between tags with the arrow keys and reaches one by focusTarget", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const stop = wrapper
                .findAll(".folio-tag")
                .find((tag) => tag.attributes("tabindex") === "0")!;
            await stop.trigger("keydown", { key: "ArrowRight" });
            const next = wrapper
                .findAll(".folio-tag")
                .find((tag) => tag.attributes("tabindex") === "0")!;
            expect(next.attributes("data-target")).not.toBe(
                stop.attributes("data-target"),
            );
            expect(document.activeElement).toBe(next.element);
            (
                wrapper.vm as unknown as { focusTarget: (id: string) => void }
            ).focusTarget(`material:${FIRST}`);
            expect(document.activeElement).toBe(tagOf(wrapper, FIRST).element);
            wrapper.unmount();
        });

        it("lights the previewed material and fades the others", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await wrapper.setProps({ preview: SECOND });
            const [big, small] = zoneOf(wrapper);
            expect(small.classes()).toContain("is-previewed");
            expect(small.classes()).not.toContain("is-faded");
            expect(big.classes()).toContain("is-faded");
            expect(tagOf(wrapper, SECOND).classes()).toContain("is-previewed");
            expect(tagOf(wrapper, FIRST).classes()).not.toContain(
                "is-previewed",
            );
            await wrapper.setProps({ preview: null });
            expect(big.classes()).not.toContain("is-faded");
            expect(small.classes()).not.toContain("is-previewed");
            wrapper.unmount();
        });

        it("emits the material under the pointer or the focus, and null when it leaves", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await tagOf(wrapper, FIRST).trigger("mouseenter");
            await tagOf(wrapper, FIRST).trigger("mouseleave");
            await tagOf(wrapper, SECOND).trigger("focusin");
            await tagOf(wrapper, SECOND).trigger("focusout");
            await zoneOf(wrapper)[1].trigger("mouseover");
            await zoneOf(wrapper)[1].trigger("mouseout");
            expect(wrapper.emitted("preview")).toEqual([
                [FIRST],
                [null],
                [SECOND],
                [null],
                [SECOND],
                [null],
            ]);
            wrapper.unmount();
        });

        it("marks the open material and fades the others, a preview coming first", async () => {
            const wrapper = mountMaterials({
                focus: { kind: "characterization", id: FIRST },
            });
            await flushPromises();
            const zones = zoneOf(wrapper);
            const open = zones.filter((zone) => zone.classes("is-open"));
            const faded = zones.filter((zone) => zone.classes("is-faded"));
            expect(open).toHaveLength(1);
            expect(faded).toHaveLength(1);
            expect(faded[0].classes()).not.toContain("is-open");
            expect(tagOf(wrapper, FIRST).classes()).toContain("is-focused");
            expect(tagOf(wrapper, SECOND).classes()).not.toContain(
                "is-focused",
            );
            await wrapper.setProps({ preview: SECOND });
            expect(faded[0].classes()).toContain("is-previewed");
            expect(faded[0].classes()).not.toContain("is-faded");
            wrapper.unmount();
        });

        it("only toggles classes when the preview or the focus changes, never redrawing", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const geoJson = vi.spyOn(L, "geoJSON");
            const [big] = zoneOf(wrapper);
            const tag = tagOf(wrapper, FIRST).element;
            await wrapper.setProps({ preview: FIRST });
            await wrapper.setProps({
                focus: { kind: "characterization", id: SECOND },
            });
            await wrapper.setProps({ preview: null, focus: null });
            expect(geoJson).not.toHaveBeenCalled();
            expect(zoneOf(wrapper)[0].element).toBe(big.element);
            expect(tagOf(wrapper, FIRST).element).toBe(tag);
            wrapper.unmount();
        });

        it("keeps the open and previewed state through a redraw", async () => {
            const wrapper = mountMaterials({
                focus: { kind: "characterization", id: FIRST },
                preview: SECOND,
            });
            await flushPromises();
            await wrapper.setProps({
                characterizations: [first(), second()],
            });
            const [big, small] = zoneOf(wrapper);
            expect(big.classes()).toContain("is-open");
            expect(small.classes()).toContain("is-previewed");
            expect(tagOf(wrapper, FIRST).classes()).toContain("is-focused");
            expect(tagOf(wrapper, SECOND).classes()).toContain("is-previewed");
            wrapper.unmount();
        });

        it("draws no tag in the analyses view or with the materials layer off", async () => {
            const analyses = mountMaterials({ view: "analyses" });
            await flushPromises();
            expect(analyses.find(".folio-tag").exists()).toBe(false);
            analyses.unmount();
            const off = mountMaterials({
                layers: { ...LAYERS, characterizations: false },
            });
            await flushPromises();
            expect(off.find(".folio-tag").exists()).toBe(false);
            off.unmount();
        });

        it("anchors a point zone's tag on the point", async () => {
            const wrapper = mountMaterials({
                characterizations: [
                    {
                        ...first(),
                        zone: {
                            ...ZONE,
                            shape: { type: "point", x: 100, y: 100 },
                        },
                    },
                ],
            });
            await flushPromises();
            expect(wrapper.find(".folio-tag").exists()).toBe(true);
            expect(wrapper.find("path.folio-material").exists()).toBe(true);
            wrapper.unmount();
        });

        it("names the tag with its full text, since it is cut at its width", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            expect(wrapper.find(".folio-tag").attributes("title")).toBe(
                "Vermilion",
            );
            wrapper.unmount();
        });

        it("never moves a zone: the smaller material inside the open one stays after it and answers the click", async () => {
            const wrapper = mountMaterials({
                focus: { kind: "characterization", id: FIRST },
            });
            await flushPromises();
            const before = [...zoneOf(wrapper)[0].element.parentNode!.children];
            const [big, small] = zoneOf(wrapper);
            await wrapper.setProps({ preview: SECOND });
            const paths = [...big.element.parentNode!.children];
            expect(paths).toEqual(before);
            expect(paths.indexOf(small.element)).toBeGreaterThan(
                paths.indexOf(big.element),
            );
            await small.trigger("click");
            expect(wrapper.emitted("select")?.at(-1)).toEqual([
                { kind: "characterization", id: SECOND },
            ]);
            wrapper.unmount();
        });

        it("keeps a component outline inside the open material's zone after it", async () => {
            const zone = documentComponent(1).zones[0];
            const wrapper = mountMaterials({
                focus: { kind: "characterization", id: FIRST },
                components: [
                    documentComponent(1, {
                        zones: [
                            {
                                ...zone,
                                shape: {
                                    type: "rect" as const,
                                    x: 100,
                                    y: 100,
                                    w: 100,
                                    h: 100,
                                },
                            },
                        ],
                    }),
                ],
            });
            await flushPromises();
            const open = zoneOf(wrapper).find((entry) =>
                entry.classes("is-open"),
            )!;
            const outline = wrapper.get("path.folio-component-zone").element;
            const paths = [...open.element.parentNode!.children];
            expect(paths.indexOf(outline)).toBeGreaterThan(
                paths.indexOf(open.element),
            );
            wrapper.unmount();
        });

        it("never reorders a path when the preview or the focus changes", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const front = vi.spyOn(L.Path.prototype, "bringToFront");
            await wrapper.setProps({ preview: FIRST });
            await wrapper.setProps({
                focus: { kind: "characterization", id: SECOND },
            });
            await wrapper.setProps({ preview: SECOND, focus: null });
            expect(front).not.toHaveBeenCalled();
            wrapper.unmount();
        });

        it("ends the preview when a redraw replaces the zone under the pointer, which survives", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await zoneOf(wrapper)[1].trigger("mouseover");
            await wrapper.setProps({ characterizations: [first(), second()] });
            expect(wrapper.emitted("preview")?.at(-1)).toEqual([null]);
            wrapper.unmount();
        });

        it("leaves the page alone when the previewed or open material has no zone on it", async () => {
            const wrapper = mountMaterials({
                characterizations: [first(), second(), characterization(3)],
            });
            await flushPromises();
            await wrapper.setProps({ preview: uuid(503) });
            expect(
                zoneOf(wrapper).some((zone) => zone.classes("is-faded")),
            ).toBe(false);
            await wrapper.setProps({
                preview: null,
                focus: { kind: "characterization", id: uuid(503) },
            });
            expect(
                zoneOf(wrapper).some(
                    (zone) =>
                        zone.classes("is-faded") || zone.classes("is-open"),
                ),
            ).toBe(false);
            wrapper.unmount();
        });

        it("ends the preview when a redraw drops the zone under the pointer", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await zoneOf(wrapper)[1].trigger("mouseover");
            await wrapper.setProps({ characterizations: [first()] });
            expect(wrapper.emitted("preview")?.at(-1)).toEqual([null]);
            wrapper.unmount();
        });

        it("ends the preview when a redraw drops the tag being hovered", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            await tagOf(wrapper, SECOND).trigger("mouseenter");
            await wrapper.setProps({ characterizations: [first()] });
            expect(wrapper.emitted("preview")?.at(-1)).toEqual([null]);
            wrapper.unmount();
        });

        it("keeps the preview of a focused tag when the pointer leaves it", async () => {
            const wrapper = mountMaterials();
            await flushPromises();
            const tag = tagOf(wrapper, SECOND);
            (tag.element as HTMLElement).focus();
            await tag.trigger("focusin");
            await tag.trigger("mouseleave");
            expect(wrapper.emitted("preview")?.at(-1)).toEqual([SECOND]);
            (tag.element as HTMLElement).blur();
            await tag.trigger("focusout");
            expect(wrapper.emitted("preview")?.at(-1)).toEqual([null]);
            wrapper.unmount();
        });

        it("lays the tags out again once the fonts are loaded", async () => {
            let loaded = () => {};
            Object.defineProperty(document, "fonts", {
                configurable: true,
                value: { ready: new Promise<void>((done) => (loaded = done)) },
            });
            const wrapper = mountMaterials();
            await flushPromises();
            const before = (tagOf(wrapper, FIRST).element as HTMLElement).style
                .transform;
            const height = vi
                .spyOn(HTMLElement.prototype, "offsetHeight", "get")
                .mockReturnValue(24);
            const width = vi
                .spyOn(HTMLElement.prototype, "offsetWidth", "get")
                .mockReturnValue(100);
            loaded();
            await flushPromises();
            expect(
                (tagOf(wrapper, FIRST).element as HTMLElement).style.transform,
            ).not.toBe(before);
            height.mockRestore();
            width.mockRestore();
            wrapper.unmount();
            delete (document as unknown as Record<string, unknown>).fonts;
        });

        describe("with measured tags", () => {
            let width: PropertyDescriptor | undefined;
            let height: PropertyDescriptor | undefined;
            let size = 24;

            beforeEach(() => {
                size = 24;
                width = Object.getOwnPropertyDescriptor(
                    HTMLElement.prototype,
                    "offsetWidth",
                );
                height = Object.getOwnPropertyDescriptor(
                    HTMLElement.prototype,
                    "offsetHeight",
                );
                Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
                    configurable: true,
                    get: () => (size ? 100 : 0),
                });
                Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
                    configurable: true,
                    get: () => size,
                });
            });

            afterEach(() => {
                for (const [name, descriptor] of [
                    ["offsetWidth", width],
                    ["offsetHeight", height],
                ] as const) {
                    if (descriptor) {
                        Object.defineProperty(
                            HTMLElement.prototype,
                            name,
                            descriptor,
                        );
                    } else {
                        delete (
                            HTMLElement.prototype as unknown as Record<
                                string,
                                unknown
                            >
                        )[name];
                    }
                }
            });

            const UNIT = { x: 16, y: 16, read: true };
            const unitCanvas = () => ({
                ...canvasWithImage(),
                zoneUnit: UNIT,
            });
            /** A rect whose north-west corner is the same pixel for every n. */
            const rect = (n: number, w: number, h: number) =>
                characterization(n, {
                    zone: {
                        ...ZONE,
                        shape: { type: "rect", x: 1600, y: 800, w, h },
                    },
                });
            const tagByTarget = (
                wrapper: ReturnType<typeof mountMaterials>,
                n: number,
            ) => wrapper.find(`[data-target="material:${uuid(500 + n)}"]`);
            const shift = (
                wrapper: ReturnType<typeof mountMaterials>,
                n: number,
            ): [number, number] => {
                const found = /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(
                    (tagByTarget(wrapper, n).element as HTMLElement).style
                        .transform,
                );
                return found ? [Number(found[1]), Number(found[2])] : [0, 0];
            };

            it("anchors the tag of a polygon on one of its vertices, not on the corner of its box", async () => {
                const wrapper = mountMaterials({
                    canvas: unitCanvas(),
                    characterizations: [
                        characterization(1, {
                            zone: {
                                ...ZONE,
                                shape: {
                                    type: "polygon",
                                    points: [
                                        [1600, 800],
                                        [3200, 200],
                                        [3200, 3200],
                                        [400, 2800],
                                    ],
                                },
                            },
                        }),
                    ],
                });
                await flushPromises();
                const host = wrapper.find(".folio-tag-host")
                    .element as HTMLElement;
                // (1600, 800) px at 16 px per unit and 4 layer pixels per unit; the box corner is (100, 50).
                expect(
                    Math.abs(parseFloat(host.style.left) - 400),
                ).toBeLessThanOrEqual(1);
                expect(
                    Math.abs(parseFloat(host.style.top) - 200),
                ).toBeLessThanOrEqual(1);
                wrapper.unmount();
            });

            it("puts a free tag over its first vertex, its left edge on it", async () => {
                const wrapper = mountMaterials({
                    canvas: unitCanvas(),
                    characterizations: [rect(1, 1600, 1600)],
                });
                await flushPromises();
                expect(shift(wrapper, 1)).toEqual([0, -26]);
                wrapper.unmount();
            });

            it("moves a tag whose vertex is taken to another vertex of its own zone, not down", async () => {
                const wrapper = mountMaterials({
                    canvas: unitCanvas(),
                    characterizations: [
                        rect(1, 1600, 1600),
                        rect(2, 2400, 4800),
                    ],
                });
                await flushPromises();
                expect(shift(wrapper, 1)).toEqual([0, -26]);
                const [dx, dy] = shift(wrapper, 2);
                // The north-east corner is 150 units, 600 layer pixels, from the first vertex; the tag ends on its left.
                expect(Math.abs(dx - 500)).toBeLessThanOrEqual(1);
                expect(dy).toBe(-26);
                wrapper.unmount();
            });

            it("lays the tags out again when the zoom changes", async () => {
                const wrapper = mountMaterials({
                    canvas: unitCanvas(),
                    characterizations: [
                        rect(1, 1600, 1600),
                        rect(2, 2400, 4800),
                    ],
                });
                await flushPromises();
                expect(shift(wrapper, 2)[0]).toBeGreaterThan(100);
                size = 0;
                await wrapper.find(".controls button").trigger("click");
                await flushPromises();
                expect(shift(wrapper, 1)).toEqual([0, -2]);
                expect(shift(wrapper, 2)).toEqual([0, -2]);
                wrapper.unmount();
            });

            it("reads the tags in the order they are shown, not the order of their first vertices", async () => {
                const wrapper = mountMaterials({
                    canvas: unitCanvas(),
                    characterizations: [
                        rect(1, 1600, 1600),
                        rect(2, 2400, 4800),
                        {
                            ...rect(3, 1600, 1600),
                            zone: {
                                ...ZONE,
                                shape: {
                                    type: "rect",
                                    x: 2400,
                                    y: 800,
                                    w: 1600,
                                    h: 1600,
                                },
                            },
                        },
                    ],
                });
                await flushPromises();
                const stop = tagByTarget(wrapper, 1);
                await stop.trigger("keydown", { key: "ArrowRight" });
                expect(document.activeElement).toBe(
                    tagByTarget(wrapper, 3).element,
                );
                wrapper.unmount();
            });
        });

        describe("evidence markers", () => {
            it("are indicators in the materials view: no button, no tab stop, hidden from assistive technology", async () => {
                const wrapper = mountMaterials({ lit: new Set([uuid(102)]) });
                await flushPromises();
                const marker = wrapper.find(`#folio-marker-${uuid(102)}`);
                expect(marker.exists()).toBe(true);
                expect(marker.classes()).toEqual(
                    expect.arrayContaining(["is-evidence", "is-lit"]),
                );
                expect(marker.attributes("aria-hidden")).toBe("true");
                expect(marker.attributes("role")).toBeUndefined();
                expect(marker.attributes("tabindex")).toBeUndefined();
                expect(marker.attributes("aria-label")).toBeUndefined();
                wrapper.unmount();
            });

            it("take no click, and are not reached by the keyboard", async () => {
                const wrapper = mountMaterials({ lit: new Set([uuid(102)]) });
                await flushPromises();
                const marker = wrapper.find(`#folio-marker-${uuid(102)}`);
                const host = marker.element.closest(".leaflet-marker-icon")!;
                expect(host.classList).not.toContain("leaflet-interactive");
                await marker.trigger("click");
                expect(wrapper.emitted("select")).toBeUndefined();
                (
                    wrapper.vm as unknown as {
                        focusTarget: (id: string) => void;
                    }
                ).focusTarget(uuid(102));
                expect(document.activeElement).not.toBe(marker.element);
                expect(
                    wrapper
                        .findAll("[role=button]")
                        .map((entry) => entry.attributes("data-target")),
                ).toEqual([`material:${FIRST}`, `material:${SECOND}`]);
                wrapper.unmount();
            });

            it("stay buttons in the analyses view", async () => {
                const wrapper = mountMaterials({ view: "analyses" });
                await flushPromises();
                const marker = wrapper.find(`#folio-marker-${uuid(102)}`);
                expect(marker.attributes("role")).toBe("button");
                expect(marker.classes()).not.toContain("is-evidence");
                expect(marker.attributes("aria-hidden")).toBeUndefined();
                await marker.trigger("click");
                expect(wrapper.emitted("select")?.at(-1)).toEqual([
                    { kind: "analysis", id: uuid(102) },
                ]);
                wrapper.unmount();
            });
        });
    });

    it("shows the no-image state when the canvas has no image service", async () => {
        const canvas = {
            ...canvasWithImage(),
            image: { service: null, url: null, width: 1, height: 1 },
        };
        const wrapper = mountFolio({ canvas });
        await flushPromises();
        expect(wrapper.text()).toContain("No image for this page");
        expect(iiif).not.toHaveBeenCalled();
        expect(wrapper.findAll("[data-target]")).toHaveLength(2);
        wrapper.unmount();
    });

    it("lays an imaging layer at its opacity and puts it under the curtain", async () => {
        const overlay = {
            key: "a:0",
            url: "https://iiif.example/pb/full/!2048,2048/0/default.jpg",
            bounds: [
                [-1, 0],
                [0, 2],
            ] as [[number, number], [number, number]],
            opacity: 0.5,
            label: "Pb",
            fallbackUrls: [],
        };
        const wrapper = mountFolio({ overlays: [overlay] });
        await flushPromises();
        const image = wrapper.find("img.folio-overlay");
        expect(image.attributes("src")).toBe(overlay.url);
        expect((image.element as HTMLElement).style.opacity).toBe("0.5");
        await wrapper.setProps({ curtain: "a:0" });
        expect(sideBySide).toHaveBeenCalledWith([], expect.anything());
        wrapper.unmount();
    });

    it("says when a laid map does not load and lays it again on Retry", async () => {
        const overlay = {
            key: "a:0",
            url: "https://iiif.example/pb/full/!253,271/0/default.jpg",
            bounds: [
                [-1, 0],
                [0, 2],
            ] as [[number, number], [number, number]],
            opacity: 0.5,
            label: "Pb",
            fallbackUrls: [],
        };
        const wrapper = mountFolio({ overlays: [overlay] });
        await flushPromises();
        const first = wrapper.find("img.folio-overlay").element;
        first.dispatchEvent(new Event("error"));
        await flushPromises();
        const status = wrapper.find(".overlay-failed");
        expect(status.attributes("role")).toBe("status");
        expect(status.text()).toContain("Map unavailable (image server)");
        await status.find("button").trigger("click");
        await flushPromises();
        expect(wrapper.find(".overlay-failed").exists()).toBe(false);
        expect(wrapper.find("img.folio-overlay").element).not.toBe(first);
        wrapper.unmount();
    });

    describe("with the real leaflet-iiif", () => {
        it("follows later page changes and unmounts while an info.json never answers", async () => {
            const factory = await realIiif(() => new Promise(() => undefined));
            const wrapper = mountFolio({
                canvas: canvasFrom("https://dead.example/a"),
            });
            await flushPromises();
            await wrapper.setProps({
                canvas: canvasFrom("https://dead.example/b"),
            });
            await wrapper.setProps({
                canvas: canvasFrom("https://dead.example/c"),
            });
            await flushPromises();
            expect(factory.mock.calls.map(([url]) => url)).toEqual([
                "https://dead.example/a/info.json",
                "https://dead.example/b/info.json",
                "https://dead.example/c/info.json",
            ]);
            expect(() => wrapper.unmount()).not.toThrow();
        });

        it("says when the page image is unavailable and asks again on Retry", async () => {
            const factory = await realIiif(async () =>
                Promise.reject(new TypeError("Failed to fetch")),
            );
            const wrapper = mountFolio({
                canvas: canvasFrom("https://dead.example/a"),
            });
            await flushPromises();
            const status = wrapper.find(".page-failed");
            expect(status.attributes("role")).toBe("status");
            expect(status.text()).toContain("Page image unavailable");
            await status.find("button").trigger("click");
            await flushPromises();
            expect(factory).toHaveBeenCalledTimes(2);
            wrapper.unmount();
        });

        it("lays the next page after an image host that refuses its info.json", async () => {
            await realIiif(async (url) =>
                url.startsWith("https://dead.example")
                    ? Promise.reject(new TypeError("Failed to fetch"))
                    : jsonResponse(infoJson(url.replace("/info.json", ""))),
            );
            const wrapper = mountFolio({
                canvas: canvasFrom("https://dead.example/a"),
            });
            await flushPromises();
            await wrapper.setProps({
                canvas: canvasFrom("https://iiif.example/b"),
            });
            await flushPromises();
            expect(pageLayers(wrapper)).toBe(1);
            expect(() => wrapper.unmount()).not.toThrow();
        });

        it("never lays a page left before its info.json arrived", async () => {
            let answerFirst: () => void = () => undefined;
            await realIiif(
                (url) =>
                    new Promise((resolve) => {
                        const response = jsonResponse(
                            infoJson(url.replace("/info.json", "")),
                        );
                        if (url.includes("/a/")) {
                            answerFirst = () => resolve(response);
                        } else {
                            resolve(response);
                        }
                    }),
            );
            const wrapper = mountFolio({
                canvas: canvasFrom("https://slow.example/a"),
            });
            await flushPromises();
            await wrapper.setProps({
                canvas: canvasFrom("https://iiif.example/b"),
            });
            await flushPromises();
            answerFirst();
            await flushPromises();
            expect(pageLayers(wrapper)).toBe(1);
            wrapper.unmount();
        });
    });

    describe("with marker groups", () => {
        const NEAR = [
            annotation(1, { shape: { type: "point", x: 100, y: 100 } }),
            annotation(2, { shape: { type: "point", x: 300, y: 100 } }),
        ];
        const SAME_SPOT = [
            annotation(1, { shape: { type: "point", x: 100, y: 100 } }),
            annotation(2, { shape: { type: "point", x: 100, y: 100 } }),
        ];
        /** markercluster animates its regrouping with timeouts (jsdom has CSS transitions). */
        async function afterRegrouping(): Promise<void> {
            await vi.advanceTimersByTimeAsync(1000);
            await flushPromises();
        }

        beforeEach(() => {
            vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        });

        afterEach(() => {
            vi.useRealTimers();
        });

        const NO_IMAGE = {
            ...canvasWithImage(),
            image: { service: null, url: null, width: 1, height: 1 },
        };

        it("keeps the folio a single tab stop when markers are grouped", async () => {
            const wrapper = mountFolio({ annotations: NEAR });
            await flushPromises();
            expect(wrapper.find(".folio-cluster").exists()).toBe(true);
            expect(wrapper.findAll('.folio [tabindex="0"]')).toHaveLength(1);
            wrapper.unmount();
        });

        it("zooms into a group from the keyboard and focuses its first marker", async () => {
            const wrapper = mountFolio({ annotations: NEAR });
            await afterRegrouping();
            await wrapper.find(".folio-cluster").trigger("keydown", {
                key: "Enter",
            });
            await afterRegrouping();
            expect(wrapper.find(".folio-cluster").exists()).toBe(false);
            const focused = document.activeElement as HTMLElement;
            expect(focused.dataset.target).toBe(uuid(101));
            expect(focused.tabIndex).toBe(0);
            wrapper.unmount();
        });

        it("counts in a group the analyses the filters keep, and dims a group with none", async () => {
            const dropped = NEAR.map((entry) => ({ ...entry, match: false }));
            const wrapper = mountFolio({ annotations: dropped });
            await afterRegrouping();
            const group = wrapper.find(".folio-cluster");
            expect(group.text()).toBe("0/2");
            expect(group.classes()).toContain("is-dimmed");
            expect(group.attributes("aria-label")).toBe(
                "2 analyses here, none in the filters",
            );
            await wrapper.setProps({
                annotations: [NEAR[0], dropped[1]],
            });
            await afterRegrouping();
            expect(wrapper.find(".folio-cluster").text()).toBe("1/2");
            expect(wrapper.find(".folio-cluster").classes()).not.toContain(
                "is-dimmed",
            );
            wrapper.unmount();
        });

        it("keeps the open analysis out of any group, ringed", async () => {
            const three = [
                ...NEAR,
                annotation(3, { shape: { type: "point", x: 200, y: 150 } }),
            ];
            const wrapper = mountFolio({ annotations: three });
            await afterRegrouping();
            expect(wrapper.find(".folio-cluster").text()).toBe("3");
            await wrapper.setProps({
                focus: { kind: "analysis", id: uuid(101) },
            });
            await afterRegrouping();
            expect(wrapper.find(".folio-cluster").text()).toBe("2");
            const marker = wrapper.find(`[data-target="${uuid(101)}"]`);
            expect(marker.classes()).toContain("is-focused");
            wrapper.unmount();
        });

        it("keeps the evidence of an open identified material out of any group", async () => {
            const wrapper = mountFolio({
                annotations: NEAR,
                view: "characterizations",
                lit: new Set([uuid(101), uuid(102)]),
            });
            await afterRegrouping();
            expect(wrapper.find(".folio-cluster").exists()).toBe(false);
            expect(wrapper.findAll(".folio-marker.is-lit")).toHaveLength(2);
            wrapper.unmount();
        });

        it("spreads a group at the last zoom and moves through its markers", async () => {
            const wrapper = mountFolio({
                annotations: SAME_SPOT,
                canvas: NO_IMAGE,
            });
            await afterRegrouping();
            await wrapper.find(".folio-cluster").trigger("keydown", {
                key: "Enter",
            });
            await afterRegrouping();
            const first = document.activeElement as HTMLElement;
            expect(first.classList).toContain("folio-marker");
            first.dispatchEvent(
                new KeyboardEvent("keydown", {
                    key: "ArrowRight",
                    bubbles: true,
                }),
            );
            const second = document.activeElement as HTMLElement;
            expect(second.classList).toContain("folio-marker");
            expect(second.dataset.target).not.toBe(first.dataset.target);
            wrapper.unmount();
        });
    });

    describe("with the curtain", () => {
        function layerOverlay(key: string, opacity = 0.5) {
            return {
                key,
                url: `https://iiif.example/${key}/full/!2048,2048/0/default.jpg`,
                fallbackUrls: [
                    `https://iiif.example/${key}/full/max/0/default.jpg`,
                ],
                bounds: [
                    [-1, 0],
                    [0, 2],
                ] as [[number, number], [number, number]],
                opacity,
                label: key,
                analysis: "a",
                quarter: 0 as const,
                registered: false,
                canTurn: true,
            };
        }

        it("keeps one curtain across opacity changes and layer scrolls", async () => {
            const wrapper = mountFolio({
                overlays: [layerOverlay("a:0")],
                curtain: "a:0",
            });
            await flushPromises();
            await wrapper.setProps({ overlays: [layerOverlay("a:0", 0.8)] });
            await wrapper.setProps({
                overlays: [layerOverlay("a:1", 0.8)],
                curtain: "a:1",
            });
            expect(sideBySide).toHaveBeenCalledTimes(1);
            const control = sideBySide.mock.results[0].value;
            expect(control.remove).not.toHaveBeenCalled();
            expect(control.setRightLayers).toHaveBeenCalled();
            wrapper.unmount();
        });

        it("clips each laid layer through a pane of its own", async () => {
            const wrapper = mountFolio({
                overlays: [layerOverlay("a:0")],
                curtain: "a:0",
            });
            await flushPromises();
            const image = wrapper.find("img.folio-overlay").element;
            const pane = image.parentElement!;
            expect(pane.classList).toContain("leaflet-pane");
            expect(pane.classList).not.toContain("leaflet-overlay-pane");
            const [, under] = sideBySide.mock.calls[0] as unknown as [
                unknown,
                { getContainer: () => HTMLElement },
            ];
            expect(under.getContainer()).toBe(pane);
            wrapper.unmount();
        });

        it("names the curtain's range", async () => {
            const wrapper = mountFolio({
                overlays: [layerOverlay("a:0")],
                curtain: "a:0",
            });
            await flushPromises();
            const control = sideBySide.mock.results[0].value;
            expect(control._range.getAttribute("aria-label")).toBe(
                "Curtain position",
            );
            wrapper.unmount();
        });
    });

    describe("with the layer controls", () => {
        function laidLayer(key: string, patch: Record<string, unknown> = {}) {
            return {
                key,
                url: `https://iiif.example/${key}/full/!2048,2048/0/default.jpg`,
                fallbackUrls: [],
                bounds: [
                    [-20, 0],
                    [0, 30],
                ] as [[number, number], [number, number]],
                opacity: 0.5,
                label: key,
                analysis: "a",
                quarter: 0 as const,
                registered: true,
                canTurn: true,
                ...patch,
            };
        }

        function bars(wrapper: { element: Element }): HTMLElement[] {
            return [
                ...wrapper.element.querySelectorAll<HTMLElement>(
                    "[role=toolbar]",
                ),
            ];
        }

        function press(bar: HTMLElement, action: string): void {
            bar.querySelector<HTMLElement>(`[data-action=${action}]`)!.click();
        }

        it("puts one toolbar on the map for each laid layer and drops it with the layer", async () => {
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0"), laidLayer("a:1")],
            });
            await flushPromises();
            expect(bars(wrapper)).toHaveLength(2);
            expect(
                bars(wrapper).map((bar) => bar.getAttribute("aria-label")),
            ).toEqual(["Layer on the page: a:0", "Layer on the page: a:1"]);
            await wrapper.setProps({ overlays: [laidLayer("a:1")] });
            await flushPromises();
            expect(bars(wrapper)).toHaveLength(1);
            await wrapper.setProps({ overlays: [] });
            await flushPromises();
            expect(bars(wrapper)).toHaveLength(0);
            expect(
                wrapper.element.querySelectorAll(".layer-controls-host"),
            ).toHaveLength(0);
            wrapper.unmount();
        });

        it("anchors each toolbar to its layer's corner on the map", async () => {
            const wrapper = mountFolio({ overlays: [laidLayer("a:0")] });
            await flushPromises();
            const host = bars(wrapper)[0].parentElement!;
            expect(host.parentElement?.classList).toContain(
                "leaflet-container",
            );
            expect(host.style.position).toBe("absolute");
            expect(host.style.left).not.toBe("");
            expect(host.style.top).not.toBe("");
            wrapper.unmount();
        });

        it("emits the layer's key with each control", async () => {
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0")],
                adjusting: "a:0",
                curtain: "a:0",
            });
            await flushPromises();
            const [bar] = bars(wrapper);
            press(bar, "turn-right");
            press(bar, "turn-left");
            press(bar, "adjust");
            press(bar, "curtain");
            press(bar, "capture");
            press(bar, "reset");
            expect(wrapper.emitted("layer-turn")).toEqual([
                ["a:0", 1],
                ["a:0", -1],
            ]);
            expect(wrapper.emitted("layer-adjust")).toEqual([["a:0", false]]);
            expect(wrapper.emitted("layer-curtain")).toEqual([["a:0", false]]);
            expect(wrapper.emitted("layer-capture")).toEqual([["a:0"]]);
            expect(wrapper.emitted("layer-reset")).toEqual([["a:0"]]);
            wrapper.unmount();
        });

        describe("capturing the folio under a layer", () => {
            function stubImage(outcome: "load" | "error") {
                class Fake {
                    onload: (() => void) | null = null;
                    onerror: (() => void) | null = null;
                    set src(_: string) {
                        queueMicrotask(() => this[`on${outcome}`]?.());
                    }
                }
                vi.stubGlobal("Image", Fake);
            }

            beforeEach(() => {
                iiif = stubIiifLayer({ size: { w: 2000, h: 3000 } });
                vi.stubGlobal(
                    "fetch",
                    vi.fn(async () => ({
                        ok: true,
                        json: async () => ({ width: 800, height: 600 }),
                    })),
                );
            });

            afterEach(() => vi.unstubAllGlobals());

            it("emits the url of the region, at most the layer's size, with the analysis and page it was taken for", async () => {
                stubImage("load");
                const wrapper = mountFolio({
                    overlays: [
                        laidLayer("a:0", {
                            bounds: [
                                [-5, 0],
                                [0, 5],
                            ],
                            service: "https://iiif.example/layer",
                        }),
                    ],
                });
                await flushPromises();
                press(bars(wrapper)[0], "capture");
                await flushPromises();
                const [key, capture, origin] = (
                    wrapper.emitted("captured") as unknown as [
                        [
                            string,
                            { url: string; width: number; height: number },
                            { analysis: string; canvas: string },
                        ],
                    ]
                )[0];
                expect(key).toBe("a:0");
                expect(origin).toEqual({
                    analysis: "a",
                    canvas: expect.any(String),
                });
                expect(capture.width).toBe(800);
                expect(capture.height).toBe(600);
                expect(capture.url).toMatch(
                    /^https:\/\/iiif\.example\/image\/f12r\/\d+,\d+,\d+,\d+\/\d+,\d+\/0\/default\.jpg$/,
                );
                const [region, size] = capture.url.split("/").slice(-4);
                const [, , rw, rh] = region.split(",").map(Number);
                const [w, h] = size.split(",").map(Number);
                expect(w).toBeLessThanOrEqual(rw);
                expect(h).toBeLessThanOrEqual(rh);
                expect(wrapper.emitted("capture-failed")).toBeUndefined();
                wrapper.unmount();
            });

            it("emits capture-failed when the image server does not answer", async () => {
                stubImage("error");
                const wrapper = mountFolio({
                    overlays: [
                        laidLayer("a:0", {
                            bounds: [
                                [-5, 0],
                                [0, 5],
                            ],
                            service: "https://iiif.example/layer",
                        }),
                    ],
                });
                await flushPromises();
                press(bars(wrapper)[0], "capture");
                await flushPromises();
                expect(wrapper.emitted("capture-failed")).toEqual([
                    ["a:0", "server"],
                ]);
                expect(wrapper.emitted("captured")).toBeUndefined();
                wrapper.unmount();
            });

            it("emits capture-failed for a layer off the page", async () => {
                stubImage("load");
                const wrapper = mountFolio({
                    overlays: [
                        laidLayer("a:0", {
                            bounds: [
                                [900, 900],
                                [905, 905],
                            ],
                            service: "https://iiif.example/layer",
                        }),
                    ],
                });
                await flushPromises();
                press(bars(wrapper)[0], "capture");
                await flushPromises();
                expect(wrapper.emitted("capture-failed")).toEqual([
                    ["a:0", "off-page"],
                ]);
                wrapper.unmount();
            });

            it("captures the part of a box that runs off the page and says where it lies in the layer", async () => {
                stubImage("load");
                const wrapper = mountFolio({
                    overlays: [
                        laidLayer("a:0", {
                            bounds: [
                                [-5, -2],
                                [0, 5],
                            ],
                            service: "https://iiif.example/layer",
                        }),
                    ],
                });
                await flushPromises();
                press(bars(wrapper)[0], "capture");
                await flushPromises();
                const [, capture] = (
                    wrapper.emitted("captured") as unknown as [
                        [
                            string,
                            {
                                url: string;
                                width: number;
                                height: number;
                                frame?: object;
                            },
                        ],
                    ]
                )[0];
                expect(capture.width).toBe(800);
                expect(capture.height).toBe(600);
                expect(capture.frame).toEqual({ x: 229, y: 0, w: 571, h: 600 });
                expect(capture.url).toContain("/0,");
                expect(wrapper.emitted("capture-failed")).toBeUndefined();
                wrapper.unmount();
            });
        });

        it("disables the camera on a folio without an image service", async () => {
            const wrapper = mountFolio({
                canvas: {
                    ...canvasWithImage(),
                    image: { service: null, url: null, width: 0, height: 0 },
                },
                overlays: [laidLayer("a:0")],
            });
            await flushPromises();
            const camera = bars(wrapper)[0].querySelector<HTMLElement>(
                "[data-action=capture]",
            )!;
            expect(camera.getAttribute("aria-disabled")).toBe("true");
            wrapper.unmount();
        });

        it("stacks the toolbars of two layers laid at the same corner", async () => {
            vi.spyOn(L.Map.prototype, "getSize").mockImplementation(() =>
                L.point(800, 600),
            );
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0"), laidLayer("a:1")],
            });
            await flushPromises();
            const [first, second, extra] = [
                ...wrapper.element.querySelectorAll(".layer-controls-host"),
            ] as HTMLElement[];
            expect(extra).toBeUndefined();
            const gap =
                Number.parseFloat(second.style.top) -
                Number.parseFloat(first.style.top);
            expect(gap).toBeGreaterThan(0);
            expect(second.style.left).toBe(first.style.left);
            wrapper.unmount();
        });

        it("puts the toolbar above the top edge of the layer while it is adjusted, on the corner otherwise", async () => {
            vi.spyOn(L.Map.prototype, "getSize").mockImplementation(() =>
                L.point(800, 600),
            );
            vi.spyOn(
                HTMLElement.prototype,
                "offsetHeight",
                "get",
            ).mockReturnValue(38);
            const wrapper = mountFolio({ overlays: [laidLayer("a:0")] });
            await flushPromises();
            const host = wrapper.element.querySelector(
                ".layer-controls-host",
            ) as HTMLElement;
            const onCorner = Number.parseFloat(host.style.top);
            await wrapper.setProps({ adjusting: "a:0" });
            await flushPromises();
            const above = Number.parseFloat(host.style.top);
            expect(above).toBe(onCorner - 38 - handleClearance());
            await wrapper.setProps({ adjusting: null });
            await flushPromises();
            expect(Number.parseFloat(host.style.top)).toBe(onCorner);
            wrapper.unmount();
        });

        it("hides and disables the toolbars of the other layers while one is adjusted", async () => {
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0"), laidLayer("a:1")],
            });
            await flushPromises();
            const hosts = Array.from(
                wrapper.element.querySelectorAll(".layer-controls-host"),
            ) as HTMLElement[];
            expect(hosts).toHaveLength(2);
            expect(hosts.map((host) => host.style.visibility)).toEqual([
                "",
                "",
            ]);
            await wrapper.setProps({ adjusting: "a:1" });
            await flushPromises();
            expect(hosts[0].style.visibility).toBe("hidden");
            expect(hosts[0].hasAttribute("inert")).toBe(true);
            expect(hosts[1].style.visibility).toBe("");
            expect(hosts[1].hasAttribute("inert")).toBe(false);
            await wrapper.setProps({ adjusting: null });
            await flushPromises();
            expect(hosts[0].style.visibility).toBe("");
            expect(hosts[0].hasAttribute("inert")).toBe(false);
            wrapper.unmount();
        });

        it("keeps the toolbar on the box being adjusted when the layer is redrawn", async () => {
            vi.spyOn(L.Map.prototype, "getSize").mockImplementation(() =>
                L.point(800, 600),
            );
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0")],
                adjusting: "a:0",
            });
            await flushPromises();
            const host = wrapper.element.querySelector(
                ".layer-controls-host",
            ) as HTMLElement;
            const img = wrapper.element.querySelector(
                "img.folio-overlay",
            ) as HTMLElement;
            img.dispatchEvent(
                new KeyboardEvent("keydown", {
                    key: "ArrowDown",
                    shiftKey: true,
                    bubbles: true,
                }),
            );
            const moved = host.style.top;
            await wrapper.setProps({
                overlays: [laidLayer("a:0", { opacity: 0.9 })],
            });
            await flushPromises();
            expect(host.style.top).toBe(moved);
            wrapper.unmount();
        });

        it("shows adjust and curtain pressed only on the layer they name", async () => {
            const wrapper = mountFolio({
                overlays: [laidLayer("a:0"), laidLayer("a:1")],
                adjusting: "a:1",
                curtain: "a:0",
            });
            await flushPromises();
            const pressed = bars(wrapper).map((bar) => [
                bar
                    .querySelector("[data-action=adjust]")
                    ?.getAttribute("aria-pressed"),
                bar
                    .querySelector("[data-action=curtain]")
                    ?.getAttribute("aria-pressed"),
            ]);
            expect(pressed).toEqual([
                ["false", "true"],
                ["true", "false"],
            ]);
            wrapper.unmount();
        });

        it("emits the opacity chosen for a layer as a fraction", async () => {
            const wrapper = mountFolio({ overlays: [laidLayer("a:0")] });
            await flushPromises();
            press(bars(wrapper)[0], "opacity");
            await flushPromises();
            const slider = wrapper.findComponent({ name: "Slider" });
            expect(slider.exists()).toBe(true);
            slider.vm.$emit("update:modelValue", 40);
            expect(wrapper.emitted("layer-opacity")).toEqual([["a:0", 0.4]]);
            wrapper.unmount();
        });

        describe("while a layer is adjusted", () => {
            function image(wrapper: { element: Element }, index = 0) {
                return wrapper.element.querySelectorAll<HTMLImageElement>(
                    "img.folio-overlay",
                )[index];
            }

            function drag(
                target: Element,
                from: [number, number],
                to: [number, number],
            ): void {
                for (const [type, [x, y]] of [
                    ["pointerdown", from],
                    ["pointermove", to],
                    ["pointerup", to],
                ] as const) {
                    target.dispatchEvent(
                        new MouseEvent(type, {
                            bubbles: true,
                            cancelable: true,
                            clientX: x,
                            clientY: y,
                        }),
                    );
                }
            }

            it("makes only the named layer adjustable, with its handles", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0"), laidLayer("a:1")],
                    adjusting: "a:1",
                });
                await flushPromises();
                expect(image(wrapper, 0).classList).not.toContain(
                    "is-adjusting",
                );
                expect(image(wrapper, 1).classList).toContain("is-adjusting");
                expect(image(wrapper, 1).getAttribute("aria-label")).toBe(
                    "Adjusting a:1",
                );
                const help = document.getElementById(
                    image(wrapper, 1).getAttribute("aria-describedby") ?? "",
                );
                expect(help?.textContent?.trim()).toBe(
                    "Arrows move, plus and minus scale, [ and ] turn, Escape stops.",
                );
                expect(
                    wrapper.element.querySelectorAll(".adjust-handle"),
                ).toHaveLength(4);
                wrapper.unmount();
            });

            it("emits the box of a dragged layer once the pointer is up", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                drag(image(wrapper), [100, 100], [130, 160]);
                const placed = wrapper.emitted("layer-place") as unknown as [
                    string,
                    Box,
                ][];
                expect(placed).toHaveLength(1);
                expect(placed[0]?.[0]).toBe("a:0");
                expect(placed[0]?.[1]).toMatchObject({ w: 960, h: 640 });
                expect(placed[0]?.[1].x).not.toBe(0);
                wrapper.unmount();
            });

            it("keeps the toolbar on the corner of the layer while it is dragged", async () => {
                vi.spyOn(L.Map.prototype, "getSize").mockImplementation(() =>
                    L.point(800, 600),
                );
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                const host = wrapper.element.querySelector(
                    ".layer-controls-host",
                ) as HTMLElement;
                const before = host.style.top;
                drag(image(wrapper), [100, 100], [130, 160]);
                expect(host.style.top).not.toBe(before);
                wrapper.unmount();
            });

            it("emits the box and the end of the adjustment on Escape, and hands the focus back to the Adjust button of that layer's own bar", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0"), laidLayer("a:1")],
                    adjusting: "a:1",
                });
                await flushPromises();
                image(wrapper, 1).dispatchEvent(
                    new KeyboardEvent("keydown", {
                        key: "ArrowRight",
                        bubbles: true,
                    }),
                );
                image(wrapper, 1).dispatchEvent(
                    new KeyboardEvent("keydown", {
                        key: "Escape",
                        bubbles: true,
                    }),
                );
                expect(wrapper.emitted("layer-place")).toHaveLength(1);
                expect(wrapper.emitted("layer-adjust")).toEqual([
                    ["a:1", false],
                ]);
                expect(document.activeElement).toBe(
                    bars(wrapper)[1].querySelector("[data-action=adjust]"),
                );
                wrapper.unmount();
            });

            it("keeps nothing when Escape ends an adjustment that changed nothing", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                image(wrapper).dispatchEvent(
                    new KeyboardEvent("keydown", {
                        key: "Escape",
                        bubbles: true,
                    }),
                );
                expect(wrapper.emitted("layer-place")).toBeUndefined();
                expect(wrapper.emitted("layer-adjust")).toEqual([
                    ["a:0", false],
                ]);
                wrapper.unmount();
            });

            it("turns the adjusted layer with the bracket keys", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                image(wrapper).dispatchEvent(
                    new KeyboardEvent("keydown", { key: "]", bubbles: true }),
                );
                image(wrapper).dispatchEvent(
                    new KeyboardEvent("keydown", { key: "[", bubbles: true }),
                );
                expect(wrapper.emitted("layer-turn")).toEqual([
                    ["a:0", 1],
                    ["a:0", -1],
                ]);
                wrapper.unmount();
            });

            it("does not turn a layer that cannot turn, and says so in the key help", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0", { canTurn: false })],
                    adjusting: "a:0",
                });
                await flushPromises();
                image(wrapper).dispatchEvent(
                    new KeyboardEvent("keydown", { key: "]", bubbles: true }),
                );
                expect(wrapper.emitted("layer-turn")).toBeUndefined();
                const help = document.getElementById(
                    image(wrapper).getAttribute("aria-describedby") ?? "",
                );
                expect(help?.textContent?.trim()).toBe(
                    "Arrows move, plus and minus scale, Escape stops.",
                );
                wrapper.unmount();
            });

            it("hands the turn in progress to the toolbars", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    turning: true,
                });
                await flushPromises();
                expect(
                    bars(wrapper)[0]
                        .querySelector("[data-action=turn-right]")
                        ?.getAttribute("aria-disabled"),
                ).toBe("true");
                wrapper.unmount();
            });

            it("takes the handles off when the adjustment is switched off, persisting nothing", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                await wrapper.setProps({ adjusting: null });
                expect(
                    wrapper.element.querySelectorAll(".adjust-handle"),
                ).toHaveLength(0);
                expect(image(wrapper).classList).not.toContain("is-adjusting");
                expect(wrapper.emitted("layer-place")).toBeUndefined();
                wrapper.unmount();
            });

            it("stops adjusting a layer that leaves the page", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0")],
                    adjusting: "a:0",
                });
                await flushPromises();
                await wrapper.setProps({ overlays: [] });
                await flushPromises();
                expect(
                    wrapper.element.querySelectorAll(".adjust-handle"),
                ).toHaveLength(0);
                wrapper.unmount();
            });

            it("moves the adjustment to another layer when the named one changes", async () => {
                const wrapper = mountFolio({
                    overlays: [laidLayer("a:0"), laidLayer("a:1")],
                    adjusting: "a:0",
                });
                await flushPromises();
                await wrapper.setProps({ adjusting: "a:1" });
                expect(image(wrapper, 0).classList).not.toContain(
                    "is-adjusting",
                );
                expect(image(wrapper, 1).classList).toContain("is-adjusting");
                expect(
                    wrapper.element.querySelectorAll(".adjust-handle"),
                ).toHaveLength(4);
                wrapper.unmount();
            });
        });
    });

    it("puts one marker per analysis on its first zone", async () => {
        const zones = [
            annotation(3, {
                key: "first",
                dataKind: "chemical-imaging",
                shape: { type: "rect", x: 100, y: 100, w: 800, h: 400 },
            }),
            annotation(3, {
                key: "second",
                dataKind: "chemical-imaging",
                shape: { type: "rect", x: 3000, y: 3000, w: 100, h: 100 },
            }),
        ];
        const wrapper = mountFolio({ annotations: zones });
        await flushPromises();
        expect(wrapper.findAll("path.folio-frame")).toHaveLength(2);
        const hosts = wrapper.findAll(".folio-marker-host");
        expect(hosts).toHaveLength(1);
        const centre = L.latLng(shapeCentre(zones[0].shape)!);
        const host = hosts[0].element as HTMLElement;
        // The folio opens at zoom 2 on [0, 0]: a Leaflet unit is 4 layer pixels.
        expect(
            Math.abs(parseFloat(host.style.left) - centre.lng * 4),
        ).toBeLessThanOrEqual(1);
        wrapper.unmount();
    });

    it("places a zone by the unit of its canvas", async () => {
        const zones = [
            annotation(3, {
                key: "first",
                dataKind: "chemical-imaging",
                shape: { type: "rect", x: 1600, y: 800, w: 320, h: 160 },
            }),
        ];
        const wrapper = mountFolio({
            annotations: zones,
            canvas: {
                ...canvasWithImage(),
                zoneUnit: { x: 16, y: 16, read: true },
            },
        });
        await flushPromises();
        const host = wrapper.find(".folio-marker-host").element as HTMLElement;
        // Centre (1760, 880) px at 16 px per unit: [-55, 110], 4 layer pixels per unit at zoom 2.
        expect(
            Math.abs(parseFloat(host.style.left) - 110 * 4),
        ).toBeLessThanOrEqual(1);
        wrapper.unmount();
    });

    it("places a measured zone by the frame of the live layer once it is read, an unmeasured one by its own unit", async () => {
        const stub = stubIiifLayer({ size: { w: 4000, h: 6000 } });
        const make = stub.getMockImplementation() as (url: string) => object;
        stub.mockImplementation((infoUrl: string) =>
            Object.assign(make(infoUrl), { x: 4000, y: 6000 }),
        );
        const shape = {
            type: "rect",
            x: 1600,
            y: 800,
            w: 320,
            h: 160,
        } as const;
        const wrapper = mountFolio({
            annotations: [
                annotation(3, {
                    key: "m",
                    dataKind: "chemical-imaging",
                    shape,
                }),
                annotation(4, {
                    key: "u",
                    dataKind: "chemical-imaging",
                    shape,
                    unit: { x: 8, y: 8, read: false },
                }),
            ],
            canvas: {
                ...canvasWithImage(),
                zoneUnit: { x: 16, y: 16, read: false },
            },
        });
        await flushPromises();
        const left = (n: number) =>
            parseFloat(
                (
                    wrapper.find(`#folio-marker-${uuid(100 + n)}`)
                        .element as HTMLElement
                ).closest<HTMLElement>(".folio-marker-host")!.style.left,
            );
        // maxNativeZoom 5 over a 4000 px canvas served at 4000 px: 32 px per unit; 4 layer pixels per unit at zoom 2.
        expect(Math.abs(left(3) - (1760 / 32) * 4)).toBeLessThanOrEqual(1);
        expect(Math.abs(left(4) - (1760 / 8) * 4)).toBeLessThanOrEqual(1);
        wrapper.unmount();
    });

    it("reports the live unit with the canvas it was read on once the frame resolves, and null on unmount", async () => {
        const stub = stubIiifLayer({ size: { w: 4000, h: 6000 } });
        const make = stub.getMockImplementation() as (url: string) => object;
        stub.mockImplementation((infoUrl: string) =>
            Object.assign(make(infoUrl), { x: 4000, y: 6000 }),
        );
        const wrapper = mountFolio();
        await flushPromises();
        const canvas = canvasWithImage();
        expect(wrapper.emitted("live-unit")).toEqual([
            [{ canvas: canvas.id, unit: { x: 32, y: 32, read: true } }],
        ]);
        wrapper.unmount();
        expect(wrapper.emitted("live-unit")?.at(-1)).toEqual([null]);
    });

    it("fits an imageless page to its markers once, not on every redraw", async () => {
        const fitBounds = vi.spyOn(L.Map.prototype, "fitBounds");
        const wrapper = mountFolio({
            canvas: {
                ...canvasWithImage(),
                image: { service: null, url: null, width: 1, height: 1 },
            },
        });
        await flushPromises();
        await wrapper.setProps({ slots: new Map([[uuid(101), ["A1"]]]) });
        await wrapper.setProps({ layers: { ...LAYERS } });
        expect(fitBounds).toHaveBeenCalledTimes(1);
        wrapper.unmount();
    });

    it("drops the markers of a shorter list without rebuilding the map or the page", async () => {
        const wrapper = mountFolio();
        await flushPromises();
        const created = vi.spyOn(L, "map");
        const fitBounds = vi.spyOn(L.Map.prototype, "fitBounds");
        const layers = pageLayers(wrapper);
        expect(wrapper.find(`#folio-marker-${uuid(102)}`).exists()).toBe(true);
        await wrapper.setProps({ annotations: [annotation(1)] });
        await flushPromises();
        expect(wrapper.find(`#folio-marker-${uuid(102)}`).exists()).toBe(false);
        expect(wrapper.find(`#folio-marker-${uuid(101)}`).exists()).toBe(true);
        expect(created).not.toHaveBeenCalled();
        expect(fitBounds).not.toHaveBeenCalled();
        expect(pageLayers(wrapper)).toBe(layers);
        wrapper.unmount();
    });

    it("wears the soft stage only when asked to", () => {
        const dark = mountFolio();
        expect(dark.get(".folio").classes()).not.toContain("soft");
        dark.unmount();
        const soft = mountFolio({ stage: "soft" });
        expect(soft.get(".folio").classes()).toContain("soft");
        soft.unmount();
    });
});
