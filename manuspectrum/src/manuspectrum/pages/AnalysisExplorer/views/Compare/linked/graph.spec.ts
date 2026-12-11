import { describe, expect, it } from "vitest";

import {
    AN1,
    AN2,
    BASKET,
    BY_KEY,
    BY_KEY_WITH_COMPONENT,
    C1,
    C2,
    CH1,
    CH2,
    CH3,
    D1,
    F1,
    F2,
    K1,
    SYNTHESIS,
    SYNTHESIS_WITH_COMPONENT,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/linked.ts";
import {
    layerOf,
    valueRef,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/fixtures.ts";
import { buildGraph } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/linked/graph.ts";
import {
    analysisNode,
    canvasNode,
    cellNode,
    colourNode,
    componentNode,
    documentNode,
    elementNode,
    fileNode,
    layerNode,
    materialNode,
    materialValueNode,
    pairNode,
    slotNode,
    techniqueNode,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/linked/node-id.ts";

function around(graph: ReturnType<typeof buildGraph>, id: string): string[] {
    return [...(graph.around.get(id) ?? [])].sort();
}

describe("buildGraph", () => {
    it("links each analysis of the Selection to its files, layers, technique, document, folio and slot", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: null,
        });
        expect(around(graph, analysisNode(AN1))).toEqual(
            [
                fileNode(F1),
                fileNode(F2),
                layerNode(F2, 0),
                layerNode(F2, 1),
                techniqueNode("xrf"),
                documentNode(D1),
                canvasNode(C1),
                slotNode(0),
            ].sort(),
        );
        expect(graph.nodes.has(elementNode("Fe"))).toBe(false);
    });

    it("links an identified material of the Selection to its values, objects, zone and evidence without the synthesis", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: null,
        });
        const material = materialNode(CH1);
        expect(around(graph, material)).toEqual(
            [
                colourNode(BLUE_ID),
                materialValueNode(AZURITE_ID),
                documentNode(D1),
                canvasNode(C1),
                slotNode(2),
            ].sort(),
        );
        expect([...(graph.evidence.get(material) ?? [])]).toEqual([
            analysisNode(AN1),
        ]);
        expect([...(graph.evidence.get(analysisNode(AN1)) ?? [])]).toEqual([
            material,
        ]);
        expect(graph.nodes.has(elementNode("Cu"))).toBe(false);
        expect(graph.nodes.has(materialNode(CH2))).toBe(false);
    });

    it("adds what the synthesis links: the materials citing the Selection, their elements, pairs, folios and cells", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: SYNTHESIS,
        });
        expect(around(graph, elementNode("Cu"))).toEqual(
            [materialNode(CH1), materialNode(CH2)].sort(),
        );
        expect(around(graph, pairNode(BLUE_ID, AZURITE_ID))).toEqual(
            [materialNode(CH1), materialNode(CH2)].sort(),
        );
        expect(around(graph, cellNode(C1, null, "xrf"))).toEqual(
            [analysisNode(AN1), materialNode(CH1), materialNode(CH2)].sort(),
        );
        expect(around(graph, cellNode(C2, null, "raman"))).toEqual(
            [analysisNode(AN2), materialNode(CH3)].sort(),
        );
        expect(
            [...(graph.evidence.get(analysisNode(AN1)) ?? [])].sort(),
        ).toEqual([materialNode(CH1), materialNode(CH2)].sort());
        expect(around(graph, materialNode(CH3))).toContain(documentNode(D1));
    });

    it("splits a cell by component: an analysis goes to the cell of its component, a material to the cells of its evidence analyses", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY_WITH_COMPONENT,
            synthesis: SYNTHESIS_WITH_COMPONENT,
        });
        expect(around(graph, cellNode(C1, K1, "xrf"))).toEqual(
            [analysisNode(AN1), materialNode(CH1), materialNode(CH2)].sort(),
        );
        expect(graph.nodes.has(cellNode(C1, null, "xrf"))).toBe(false);
        expect(around(graph, cellNode(C2, null, "raman"))).toEqual(
            [analysisNode(AN2), materialNode(CH3)].sort(),
        );
    });

    it("relates an analysis observing two components to both, and to a cell of each", () => {
        const second = {
            id: "00000000-0000-4000-8000-0000000009a2",
            model: "component",
            name: { value: "Border", lang: "en" },
        };
        const byKey = new Map(
            [...BY_KEY_WITH_COMPONENT].map(([key, item]) => [
                key,
                item.kind === "analysis" && item.analysis.id === AN1
                    ? {
                          ...item,
                          analysis: {
                              ...item.analysis,
                              components: [...item.analysis.components, second],
                          },
                      }
                    : item,
            ]),
        );
        const synthesis = {
            ...SYNTHESIS_WITH_COMPONENT,
            coverage: SYNTHESIS_WITH_COMPONENT.coverage.map((row) =>
                row.canvas === C1
                    ? {
                          ...row,
                          components: [
                              ...row.components,
                              { component: second, counts: row.counts },
                          ],
                      }
                    : row,
            ),
        };
        const graph = buildGraph({ basket: BASKET, byKey, synthesis });
        expect(around(graph, componentNode(K1))).toContain(analysisNode(AN1));
        expect(around(graph, componentNode(second.id))).toEqual([
            analysisNode(AN1),
        ]);
        expect(around(graph, cellNode(C1, K1, "xrf"))).toContain(
            analysisNode(AN1),
        );
        expect(around(graph, cellNode(C1, second.id, "xrf"))).toContain(
            analysisNode(AN1),
        );
    });

    it("links a component to the analyses observing it and to the materials whose summary names it, never to its cells", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY_WITH_COMPONENT,
            synthesis: SYNTHESIS_WITH_COMPONENT,
        });
        expect(around(graph, componentNode(K1))).toEqual(
            [analysisNode(AN1), materialNode(CH3)].sort(),
        );
        expect(graph.labels.get(componentNode(K1))?.value).toBe("Initial T");
        expect(around(graph, materialNode(CH3))).not.toContain(
            documentNode(K1),
        );
    });

    it("places a record on the synthesis canvases first, else where its item says", () => {
        const itemsOnly = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: null,
        });
        expect(itemsOnly.places.get(analysisNode(AN2))).toEqual([
            { document: D1, canvas: C2 },
        ]);
        const both = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: {
                ...SYNTHESIS,
                canvases: SYNTHESIS.canvases.map((entry) => ({
                    ...entry,
                    analyses: [AN2],
                })),
            },
        });
        expect(both.places.get(analysisNode(AN2))).toEqual([
            { document: D1, canvas: C1 },
            { document: D1, canvas: C2 },
        ]);
        expect(both.places.get(materialNode(CH2))).toEqual([
            { document: D1, canvas: C1 },
        ]);
    });

    it("reads only the items of the Selection, not those that left it", () => {
        const graph = buildGraph({
            basket: BASKET.slice(1),
            byKey: BY_KEY,
            synthesis: null,
        });
        expect(graph.nodes.has(analysisNode(AN1))).toBe(true);
        expect(graph.nodes.has(fileNode(F1))).toBe(false);
        expect(graph.nodes.has(slotNode(0))).toBe(false);
    });

    it("reads the symbol of each element value the synthesis names with one", () => {
        const graph = buildGraph({
            basket: BASKET,
            byKey: BY_KEY,
            synthesis: SYNTHESIS,
        });
        const copper = SYNTHESIS.pairs[0].elements[0].id;
        expect(graph.symbols.get(copper)).toBe("Cu");
        expect(
            buildGraph({ basket: BASKET, byKey: BY_KEY, synthesis: null })
                .symbols.size,
        ).toBe(0);
    });

    it("is empty for an empty Selection", () => {
        const graph = buildGraph({
            basket: [],
            byKey: BY_KEY,
            synthesis: null,
        });
        expect(graph.nodes.size).toBe(0);
    });

    describe("element layers", () => {
        const ELEMENT = valueRef("http://example.org/element-map", "Element");
        const withLayers = (layers: ReturnType<typeof layerOf>[]) => {
            const item = BY_KEY.get(BASKET[0].key)!;
            if (item.kind !== "analysis") throw new Error("analysis expected");
            const files = item.files.map((file) =>
                file.layers.length ? { ...file, layers } : file,
            );
            return new Map(BY_KEY).set(BASKET[0].key, { ...item, files });
        };
        const copper = layerOf({
            index: 0,
            label: "Cu Ka",
            content: ELEMENT,
            elements: [
                {
                    value: valueRef("http://example.org/cu", "Copper"),
                    symbol: "Cu",
                },
            ],
        });
        const other = layerOf({ index: 1, label: "Pb La" });

        it("links an analysis to the element of each of its layers and to no other", () => {
            const graph = buildGraph({
                basket: BASKET,
                byKey: withLayers([copper, other]),
                synthesis: null,
            });
            expect(around(graph, analysisNode(AN1))).toContain(
                elementNode("Cu"),
            );
            expect(around(graph, analysisNode(AN1))).not.toContain(
                elementNode("Pb"),
            );
            expect(around(graph, elementNode("Cu"))).toEqual([
                analysisNode(AN1),
            ]);
        });

        it("links every symbol of a composite layer and skips a layer without one", () => {
            const composite = layerOf({
                index: 0,
                content: ELEMENT,
                elements: [
                    { value: valueRef("e:fe", "Iron"), symbol: "Fe" },
                    { value: valueRef("e:x", "Unknown"), symbol: null },
                ],
            });
            const graph = buildGraph({
                basket: BASKET,
                byKey: withLayers([composite, other]),
                synthesis: null,
            });
            expect(around(graph, elementNode("Fe"))).toEqual([
                analysisNode(AN1),
            ]);
            expect(
                [...graph.nodes].filter((id) => id.startsWith("el:")),
            ).toEqual([elementNode("Fe")]);
        });

        it("adds no element node when no layer has a tile", () => {
            const graph = buildGraph({
                basket: BASKET,
                byKey: BY_KEY,
                synthesis: null,
            });
            expect([...graph.nodes].some((id) => id.startsWith("el:"))).toBe(
                false,
            );
        });
    });
});

const BLUE_ID = "http://example.org/blue";
const AZURITE_ID = "http://example.org/azurite";
