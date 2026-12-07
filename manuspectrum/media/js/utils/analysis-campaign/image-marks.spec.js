import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import { drawMarks, drawZones, marksOf, zonesOf } from "./image-marks";

const FRAME = {
    image: "https://iiif.test/image/1",
    width: 4429,
    height: 6074,
    zoom: 5,
};
const UNIT = 2 ** FRAME.zoom;
const cell = (value) => ({ value, degree: "typed", source: "typed" });
const at = (shape, extra = {}) => ({
    image: FRAME.image,
    width: FRAME.width,
    height: FRAME.height,
    shape,
    x: 320,
    y: 640,
    ...extra,
});
const row = (id, position, placement, source = "typed") => ({
    id,
    placement,
    cells: {
        code: cell(`code-${id}`),
        position: position ? { ...cell(position), source } : { value: null },
    },
});

describe("marksOf", () => {
    it("draws the rows placed on this image, a point and a rectangle", () => {
        const marks = marksOf(
            [
                row("a", at("point"), "placed"),
                row("b", at("rect", { w: 64, h: 32 }), "placed"),
            ],
            FRAME,
            { current: "b" },
        );
        expect(marks).toEqual([
            {
                id: "a",
                shape: "point",
                state: "placed",
                current: false,
                label: "code-a",
                latlng: [-640 / UNIT, 320 / UNIT],
            },
            {
                id: "b",
                shape: "rect",
                state: "placed",
                current: true,
                label: "code-b",
                bounds: [
                    [-(640 + 32) / UNIT, 320 / UNIT],
                    [-640 / UNIT, (320 + 64) / UNIT],
                ],
            },
        ]);
    });

    it("keeps a position to check and leaves out the rows without a place, on another image or decided none", () => {
        const elsewhere = at("point", { image: "https://iiif.test/image/2" });
        const marks = marksOf(
            [
                row("a", at("point"), "to_check", "annotations"),
                row("b", null, "to_place"),
                row("c", elsewhere, "placed"),
                row("d", { shape: "none" }, "none"),
            ],
            FRAME,
            {},
        );
        expect(marks.map((mark) => [mark.id, mark.state])).toEqual([
            ["a", "to_check"],
        ]);
    });

    it("draws a position to check that names another image when its row sits on the page, scaled to the served frame", () => {
        const foreign = at("point", {
            image: "https://iiif.test/image/other",
            width: FRAME.width / 2,
            height: FRAME.height / 2,
        });
        const rows = [
            row("a", foreign, "to_check", "annotations"),
            row("b", foreign, "to_check", "annotations"),
            row("c", foreign, "placed"),
        ];
        const marks = marksOf(rows, FRAME, {
            onPage: (r) => r.id !== "b",
        });
        expect(marks.map((mark) => [mark.id, mark.state])).toEqual([
            ["a", "to_check"],
        ]);
        expect(marks[0].latlng).toEqual([-1280 / UNIT, 640 / UNIT]);
    });

    it("answers nothing without a frame", () => {
        expect(marksOf([row("a", at("point"), "placed")], null, {})).toEqual(
            [],
        );
    });
});

const fakeL = () => {
    const made = [];
    const make = (kind) =>
        vi.fn((geometry, options) => {
            const layer = {
                kind,
                geometry,
                options,
                tooltip: null,
                bindTooltip(content, tooltipOptions) {
                    this.tooltip = { content, tooltipOptions };
                    return this;
                },
            };
            made.push(layer);
            return layer;
        });
    return {
        made,
        L: { circleMarker: make("point"), rectangle: make("rect") },
    };
};

describe("drawMarks", () => {
    it("replaces the group's layers, one non-interactive layer per mark, labelled through textContent", () => {
        const { L, made } = fakeL();
        const group = { clearLayers: vi.fn(), addLayer: vi.fn() };
        drawMarks(L, group, [
            {
                id: "a",
                shape: "point",
                state: "placed",
                current: true,
                label: "<b>x</b>",
                latlng: [1, 2],
            },
            {
                id: "b",
                shape: "rect",
                state: "to_check",
                current: false,
                label: "code-b",
                bounds: [
                    [0, 0],
                    [1, 1],
                ],
            },
        ]);
        expect(group.clearLayers).toHaveBeenCalledTimes(1);
        expect(group.addLayer).toHaveBeenCalledTimes(2);
        const [point, rect] = made;
        expect(point.geometry).toEqual([1, 2]);
        expect(rect.geometry).toEqual([
            [0, 0],
            [1, 1],
        ]);
        expect(point.options.interactive).toBe(false);
        expect(rect.options.interactive).toBe(false);
        expect(point.options.className).toBe(
            "ac-mark ac-mark--placed ac-mark--current",
        );
        expect(rect.options.className).toBe("ac-mark ac-mark--to_check");
        expect(point.tooltip.content.nodeType).toBe(1);
        expect(point.tooltip.content.textContent).toBe("<b>x</b>");
        expect(point.tooltip.content.children).toHaveLength(0);
    });
});

describe("zonesOf", () => {
    const PAGE = { canvas: "https://iiif.test/canvas/1" };
    const zone = (label, canvas, position) => ({ label, canvas, position });

    it("outlines the rectangles of the page, in the frame's Leaflet units", () => {
        const found = zonesOf(
            [
                zone("Initial", PAGE.canvas, at("rect", { w: 64, h: 32 })),
                zone("Other page", "https://iiif.test/canvas/2", at("rect")),
            ],
            FRAME,
            PAGE,
        );
        expect(found).toEqual([
            {
                label: "Initial",
                bounds: [
                    [-(640 + 32) / UNIT, 320 / UNIT],
                    [-640 / UNIT, (320 + 64) / UNIT],
                ],
            },
        ]);
    });

    it("skips a zone without a rectangle, a zone of no page and a page without frame", () => {
        const zones = [
            zone("Point", PAGE.canvas, at("point")),
            zone("Bare", PAGE.canvas, null),
            zone("Nowhere", null, at("rect", { w: 1, h: 1 })),
        ];
        expect(zonesOf(zones, FRAME, PAGE)).toEqual([]);
        expect(zonesOf(zones, null, PAGE)).toEqual([]);
        expect(zonesOf(zones, FRAME, null)).toEqual([]);
        expect(zonesOf(undefined, FRAME, PAGE)).toEqual([]);
    });
});

describe("drawZones", () => {
    it("draws a dashed class, never interactive, labelled through textContent", () => {
        const { L, made } = fakeL();
        const group = { clearLayers: vi.fn(), addLayer: vi.fn() };
        drawZones(L, group, [
            {
                label: "<i>x</i>",
                bounds: [
                    [0, 0],
                    [1, 1],
                ],
            },
            {
                label: "",
                bounds: [
                    [2, 2],
                    [3, 3],
                ],
            },
        ]);
        expect(group.clearLayers).toHaveBeenCalledTimes(1);
        expect(group.addLayer).toHaveBeenCalledTimes(2);
        expect(made[0].options).toEqual({
            interactive: false,
            className: "ac-zone",
        });
        expect(made[0].tooltip.content.textContent).toBe("<i>x</i>");
        expect(made[0].tooltip.content.children).toHaveLength(0);
        expect(made[1].tooltip).toBeNull();
    });
});
