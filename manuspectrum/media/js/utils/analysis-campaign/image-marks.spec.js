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
const CANVAS_1 = "https://iiif.test/canvas/1";
const row = (id, position, placement, source = "typed", page = CANVAS_1) => ({
    id,
    placement,
    page,
    cells: {
        code: cell(`code-${id}`),
        position: position ? { ...cell(position), source } : { value: null },
    },
});

describe("marksOf", () => {
    it("draws the rows the server lays on this page, a point and a rectangle", () => {
        const marks = marksOf(
            [
                row("a", at("point"), "placed"),
                row("b", at("rect", { w: 64, h: 32 }), "placed"),
            ],
            FRAME,
            { current: "b", page: CANVAS_1 },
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
                number: 1,
                selected: false,
                moving: false,
                bounds: [
                    [-(640 + 32) / UNIT, 320 / UNIT],
                    [-640 / UNIT, (320 + 64) / UNIT],
                ],
            },
        ]);
    });

    it("leaves out the rows without a place, decided none, or on another page", () => {
        const marks = marksOf(
            [
                row("a", at("point"), "to_check", "annotations"),
                row("b", null, "to_place"),
                row(
                    "c",
                    at("point"),
                    "placed",
                    "typed",
                    "https://iiif.test/canvas/2",
                ),
                row("d", { shape: "none" }, "none"),
                row("e", at("point"), "placed", "typed", null),
            ],
            FRAME,
            { page: CANVAS_1 },
        );
        expect(marks.map((mark) => [mark.id, mark.state])).toEqual([
            ["a", "to_check"],
        ]);
    });

    it("draws a validated position where the position to check was, whatever the spelling of its image", () => {
        const spelled = at("point", { image: `${FRAME.image}/info.json` });
        const rows = [row("a", spelled, "to_check", "annotations")];
        const before = marksOf(rows, FRAME, { page: CANVAS_1 });
        const after = marksOf(
            [
                {
                    ...rows[0],
                    placement: "placed",
                    cells: {
                        ...rows[0].cells,
                        position: {
                            ...rows[0].cells.position,
                            source: "typed",
                        },
                    },
                },
            ],
            FRAME,
            { page: CANVAS_1 },
        );
        expect(before.map((m) => m.state)).toEqual(["to_check"]);
        expect(after.map((m) => m.state)).toEqual(["placed"]);
        expect(after[0].latlng).toEqual(before[0].latlng);
    });

    it("scales a position of another size to the served frame", () => {
        const foreign = at("point", {
            image: "https://iiif.test/image/other",
            width: FRAME.width / 2,
            height: FRAME.height / 2,
        });
        const marks = marksOf(
            [row("a", foreign, "to_check", "annotations")],
            FRAME,
            { page: CANVAS_1 },
        );
        expect(marks[0].latlng).toEqual([-1280 / UNIT, 640 / UNIT]);
    });

    it("answers nothing without a frame or a page", () => {
        const rows = [row("a", at("point"), "placed")];
        expect(marksOf(rows, null, { page: CANVAS_1 })).toEqual([]);
        expect(marksOf(rows, FRAME, {})).toEqual([]);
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

describe("marksOf for an imaging row", () => {
    const CANVAS_2 = "https://iiif.test/canvas/2";
    const rect = (image, extra = {}) => ({
        ...at("rect", { w: 100, h: 50 }),
        image,
        ...extra,
    });
    const imaging = {
        ...row(
            "img",
            {
                frames: [
                    rect(FRAME.image),
                    rect("https://iiif.test/image/2", { x: 10, y: 20 }),
                ],
            },
            "placed",
        ),
        frame_pages: [CANVAS_1, CANVAS_2],
    };

    it("draws only the frame the server lays on the page shown", () => {
        const marks = marksOf([imaging], FRAME, { page: CANVAS_1 });
        expect(marks).toHaveLength(1);
        expect(marks[0]).toMatchObject({ id: "img", shape: "rect" });
        expect(marks[0].bounds).toEqual([
            [-(640 + 50) / UNIT, 320 / UNIT],
            [-640 / UNIT, (320 + 100) / UNIT],
        ]);
        const second = marksOf([imaging], FRAME, { page: CANVAS_2 });
        expect(second).toHaveLength(1);
        expect(second[0].bounds[1]).toEqual([-20 / UNIT, (10 + 100) / UNIT]);
    });

    it("draws nothing where it has no frame", () => {
        expect(
            marksOf([imaging], FRAME, { page: "https://iiif.test/canvas/3" }),
        ).toEqual([]);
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
                checked: false,
                foreign: false,
            },
        ]);
    });

    it("says which zones the person checked on the image", () => {
        const found = zonesOf(
            [
                {
                    ...zone("Done", PAGE.canvas, at("rect", { w: 4, h: 4 })),
                    confirmed: true,
                },
                zone("Open", PAGE.canvas, at("rect", { w: 4, h: 4 })),
            ],
            FRAME,
            PAGE,
        );
        expect(found.map((z) => [z.label, z.checked])).toEqual([
            ["Done", true],
            ["Open", false],
        ]);
    });

    it("marks a zone drawn on another image than the page's", () => {
        const found = zonesOf(
            [
                {
                    ...zone("Far", PAGE.canvas, at("rect", { w: 4, h: 4 })),
                    by: "folio",
                },
                {
                    ...zone("Near", PAGE.canvas, at("rect", { w: 4, h: 4 })),
                    by: "image",
                },
            ],
            FRAME,
            PAGE,
        );
        expect(found.map((z) => [z.label, z.foreign])).toEqual([
            ["Far", true],
            ["Near", false],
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
                checked: true,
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
        expect(made[1].options.className).toBe("ac-zone ac-zone--checked");
        expect(made[1].tooltip).toBeNull();
    });

    it("dots a zone of another image and says it is not written", () => {
        const { L, made } = fakeL();
        const group = { clearLayers: vi.fn(), addLayer: vi.fn() };
        drawZones(L, group, [
            {
                label: "Initial",
                foreign: true,
                bounds: [
                    [0, 0],
                    [1, 1],
                ],
            },
        ]);
        expect(made[0].options.className).toBe("ac-zone ac-zone--foreign");
        expect(made[0].tooltip.content.textContent).toBe(
            "Initial · on another image: not recorded",
        );
    });
});

describe("numbered marks of the selected row", () => {
    const held = {
        ...row(
            "m",
            { frames: [at("point"), at("rect", { w: 64, h: 32, x: 900 })] },
            "placed",
        ),
        frame_pages: [CANVAS_1, CANVAS_1],
    };
    const other = row("o", at("point", { x: 50 }), "placed");

    it("numbers the positions of the current row only, flags the selected and the moving one", () => {
        const marks = marksOf([held, other], FRAME, {
            current: "m",
            page: CANVAS_1,
            selected: 1,
            moving: 0,
        });
        expect(
            marks.map((m) => [m.id, m.number, m.selected, m.moving]),
        ).toEqual([
            ["m", 1, false, true],
            ["m", 2, true, false],
            ["o", undefined, undefined, undefined],
        ]);
    });

    it("draws a numbered point as a divIcon disc and a numbered zone with a permanent tag, numbers as text", () => {
        const made = [];
        const layer = (kind) => (geometry, options) => {
            const one = {
                kind,
                geometry,
                options,
                bindTooltip(content, tooltipOptions) {
                    this.tooltip = { content, tooltipOptions };
                    return this;
                },
            };
            made.push(one);
            return one;
        };
        const L = {
            marker: layer("marker"),
            circleMarker: layer("circle"),
            rectangle: layer("rect"),
            divIcon: (options) => options,
        };
        const group = { clearLayers: vi.fn(), addLayer: vi.fn() };
        drawMarks(L, group, [
            {
                id: "m",
                shape: "point",
                state: "placed",
                current: true,
                label: "x",
                number: 1,
                selected: false,
                moving: true,
                latlng: [1, 2],
            },
            {
                id: "m",
                shape: "rect",
                state: "placed",
                current: true,
                label: "x",
                number: 2,
                selected: true,
                moving: false,
                bounds: [
                    [0, 0],
                    [1, 1],
                ],
            },
        ]);
        const [disc, zone] = made;
        expect(disc.kind).toBe("marker");
        expect(disc.options.icon.html.textContent).toBe("1");
        expect(disc.options.icon.html.className).toContain("ac-mark--moving");
        expect(zone.kind).toBe("rect");
        expect(zone.options.className).toContain("ac-mark--selected");
        expect(zone.tooltip.content.textContent).toBe("2");
        expect(zone.tooltip.tooltipOptions.permanent).toBe(true);
    });
});
