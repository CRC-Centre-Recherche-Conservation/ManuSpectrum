import { describe, expect, it } from "vitest";

import {
    boundsOf,
    frameOf,
    framesOf,
    imagesOf,
    hitSpot,
    latLngOf,
    movedFrame,
    onlyFrame,
    parseCoordinates,
    pixelOf,
    positionOf,
    rectOf,
    valueOf,
    withFrame,
    withoutFrame,
} from "./place";

const SERVICE = "https://iiif.test/image/folio-1";
const layer = (extra = {}) => ({
    _infoUrl: `${SERVICE}/info.json`,
    x: 4429,
    y: 6074,
    maxNativeZoom: 5,
    ...extra,
});
const FRAME = { image: SERVICE, width: 4429, height: 6074, zoom: 5 };
const close = (actual, expected) => expect(actual).toBeCloseTo(expected, 6);

describe("frameOf", () => {
    it("reads the image service, the size and the native zoom of a ready layer", () => {
        expect(frameOf(layer())).toEqual(FRAME);
    });

    it.each([
        ["no layer", null],
        ["info.json not answered yet", layer({ x: undefined, y: undefined })],
        ["a zero width", layer({ x: 0 })],
        ["a native zoom not known", layer({ maxNativeZoom: undefined })],
        ["a negative native zoom", layer({ maxNativeZoom: -1 })],
        ["a fractional native zoom", layer({ maxNativeZoom: 2.5 })],
        ["no info url", layer({ _infoUrl: undefined })],
        ["an info url that is not an info.json", layer({ _infoUrl: SERVICE })],
    ])("refuses %s", (_name, value) => {
        expect(frameOf(value)).toBeNull();
    });
});

describe("the worked case: 729 x 1000 annotated, 4429 x 6074 served, unit 32", () => {
    const annotated = {
        image: SERVICE,
        width: 729,
        height: 1000,
        shape: "point",
        x: 364.5,
        y: 500,
    };

    it("goes from the annotated pixel to Leaflet", () => {
        const at = latLngOf(annotated, FRAME);
        close(at.lng, (364.5 * (4429 / 729)) / 32);
        close(at.lat, -(500 * (6074 / 1000)) / 32);
        close(at.lng, 69.203125);
        close(at.lat, -94.90625);
    });

    it("comes back to the same pixel of the served image", () => {
        const pixel = pixelOf(latLngOf(annotated, FRAME), FRAME);
        close(pixel.x, 2214.5);
        close(pixel.y, 3037);
        close((pixel.x * 729) / 4429, 364.5);
        close((pixel.y * 1000) / 6074, 500);
    });

    it("takes a position already in the served frame as it is", () => {
        const wire = positionOf(FRAME, { x: 2214.5, y: 3037 });
        const at = latLngOf(wire, FRAME);
        close(at.lng, 69.203125);
        close(at.lat, -94.90625);
    });

    it("reads a position without a frame in the served one", () => {
        const at = latLngOf({ shape: "point", x: 320, y: 64 }, FRAME);
        expect(at).toEqual({ lat: -2, lng: 10 });
    });

    it("lays a rectangle on the bounds of the same arithmetic", () => {
        const [[south, west], [north, east]] = boundsOf(
            { ...annotated, shape: "rect", x: 100, y: 200, w: 300, h: 400 },
            FRAME,
        );
        close(west, (100 * (4429 / 729)) / 32);
        close(east, (400 * (4429 / 729)) / 32);
        close(north, -(200 * (6074 / 1000)) / 32);
        close(south, -(600 * (6074 / 1000)) / 32);
    });

    it("moves with the native zoom of the layer, no constant", () => {
        const other = { ...FRAME, zoom: 3 };
        const at = latLngOf(
            { shape: "point", x: 800, y: 80, width: 4429, height: 6074 },
            other,
        );
        close(at.lng, (800 * 1) / 8);
        close(at.lat, -80 / 8);
        const pixel = pixelOf(at, other);
        close(pixel.x, 800);
        close(pixel.y, 80);
    });
});

describe("pixelOf", () => {
    it("is x = lng * 2^zoom, y = -lat * 2^zoom", () => {
        expect(pixelOf({ lat: -2, lng: 10 }, FRAME)).toEqual({
            x: 320,
            y: 64,
        });
    });

    it("keeps zero as zero, never minus zero", () => {
        expect(Object.is(pixelOf({ lat: 0, lng: 0 }, FRAME).y, 0)).toBe(true);
    });

    it("takes the corners of the image", () => {
        expect(pixelOf({ lat: 0, lng: 0 }, FRAME)).toEqual({ x: 0, y: 0 });
        expect(pixelOf({ lat: -6074 / 32, lng: 4429 / 32 }, FRAME)).toEqual({
            x: 4429,
            y: 6074,
        });
    });

    it.each([
        ["left of the image", { lat: -1, lng: -0.5 }],
        ["above the image", { lat: 0.5, lng: 1 }],
        ["right of the image", { lat: -1, lng: 4429 / 32 + 0.01 }],
        ["below the image", { lat: -6074 / 32 - 0.01, lng: 1 }],
    ])("is null for a click %s", (_name, latlng) => {
        expect(pixelOf(latlng, FRAME)).toBeNull();
    });

    it("is null without a frame or a position, or on a non-number", () => {
        expect(pixelOf({ lat: -1, lng: 1 }, null)).toBeNull();
        expect(pixelOf(null, FRAME)).toBeNull();
        expect(pixelOf({ lat: NaN, lng: 1 }, FRAME)).toBeNull();
    });

    it("clamps to the image when asked to", () => {
        expect(pixelOf({ lat: 1, lng: -3 }, FRAME, { clamp: true })).toEqual({
            x: 0,
            y: 0,
        });
    });
});

describe("positionOf", () => {
    it("is the wire point: image, served size, shape, pixel", () => {
        expect(positionOf(FRAME, { x: 320, y: 64 })).toEqual({
            image: SERVICE,
            width: 4429,
            height: 6074,
            shape: "point",
            x: 320,
            y: 64,
        });
    });

    it("is null for a click outside the image or without a frame", () => {
        expect(positionOf(FRAME, null)).toBeNull();
        expect(positionOf(null, { x: 1, y: 1 })).toBeNull();
    });
});

describe("rectOf", () => {
    const wire = (x, y, w, h) => ({
        image: SERVICE,
        width: 4429,
        height: 6074,
        shape: "rect",
        x,
        y,
        w,
        h,
    });

    it.each([
        ["down and right", { x: 100, y: 200 }, { x: 400, y: 700 }],
        ["up and left", { x: 400, y: 700 }, { x: 100, y: 200 }],
        ["down and left", { x: 400, y: 200 }, { x: 100, y: 700 }],
        ["up and right", { x: 100, y: 700 }, { x: 400, y: 200 }],
    ])("is normalised when dragged %s", (_name, a, b) => {
        expect(rectOf(FRAME, a, b)).toEqual(wire(100, 200, 300, 500));
    });

    it("clamps a corner dragged outside the image", () => {
        expect(rectOf(FRAME, { x: -50, y: 6000 }, { x: 500, y: 7000 })).toEqual(
            wire(0, 6000, 500, 74),
        );
        expect(rectOf(FRAME, { x: 4400, y: -5 }, { x: 5000, y: 100 })).toEqual(
            wire(4400, 0, 29, 100),
        );
    });

    it("is null for a rectangle of no area, a click and not a zone", () => {
        expect(rectOf(FRAME, { x: 5, y: 5 }, { x: 5, y: 90 })).toBeNull();
        expect(rectOf(FRAME, { x: 5, y: 5 }, { x: 90, y: 5 })).toBeNull();
        expect(rectOf(FRAME, { x: 5000, y: 5 }, { x: 6000, y: 90 })).toBeNull();
    });

    it("is null without a frame or a corner", () => {
        expect(rectOf(null, { x: 1, y: 1 }, { x: 2, y: 2 })).toBeNull();
        expect(rectOf(FRAME, null, { x: 2, y: 2 })).toBeNull();
        expect(rectOf(FRAME, { x: 1, y: 1 }, null)).toBeNull();
    });

    it("comes back to the corners it was drawn from", () => {
        const rect = rectOf(FRAME, { x: 400, y: 700 }, { x: 100, y: 200 });
        const [[south, west], [north, east]] = boundsOf(rect, FRAME);
        close(west * 32, 100);
        close(east * 32, 400);
        close(-north * 32, 200);
        close(-south * 32, 700);
    });
});

describe("hitSpot", () => {
    const point = (id, x, y, extra = {}) => ({
        id,
        position: { shape: "point", image: SERVICE, x, y, ...extra },
    });
    const here = { ...FRAME, x: 1000, y: 1000 };

    it("answers the id of the point within the tolerance", () => {
        expect(
            hitSpot([point("a", 1004, 1003), point("b", 3000, 3000)], here, 10),
        ).toBe("a");
    });

    it("answers the nearest of several", () => {
        expect(
            hitSpot(
                [point("far", 1009, 1000), point("near", 1002, 1001)],
                here,
                10,
            ),
        ).toBe("near");
    });

    it("includes the tolerance itself and excludes beyond", () => {
        expect(hitSpot([point("a", 1010, 1000)], here, 10)).toBe("a");
        expect(hitSpot([point("a", 1010.5, 1000)], here, 10)).toBeNull();
    });

    it("ignores rectangles, none, and points of another image", () => {
        const list = [
            {
                id: "r",
                position: {
                    shape: "rect",
                    image: SERVICE,
                    x: 1000,
                    y: 1000,
                    w: 5,
                    h: 5,
                },
            },
            { id: "n", position: { shape: "none" } },
            { id: "e", position: null },
            point("o", 1000, 1000, { image: "https://iiif.test/other" }),
        ];
        expect(hitSpot(list, here, 10)).toBeNull();
    });

    it("compares in the clicked frame when a point is in another size", () => {
        const annotated = point("a", 729 / 2, 500, {
            width: 729,
            height: 1000,
        });
        const centre = { ...FRAME, x: 4429 / 2, y: 6074 / 2 };
        expect(hitSpot([annotated], centre, 1)).toBe("a");
    });

    it("is null for no pixel, no list or a tolerance that is not a number", () => {
        expect(hitSpot([point("a", 1, 1)], null, 10)).toBeNull();
        expect(hitSpot(null, here, 10)).toBeNull();
        expect(hitSpot([point("a", 1000, 1000)], here, NaN)).toBeNull();
    });
});

describe("parseCoordinates", () => {
    it.each([
        ["120, 340", { x: 120, y: 340 }],
        ["120 340", { x: 120, y: 340 }],
        ["  120;340 ", { x: 120, y: 340 }],
        ["12.5, 0.25", { x: 12.5, y: 0.25 }],
        ["10 20 30 40", { x: 10, y: 20, w: 30, h: 40 }],
        ["10, 20, 30, 40", { x: 10, y: 20, w: 30, h: 40 }],
    ])("reads %j", (text, expected) => {
        expect(parseCoordinates(text)).toEqual(expected);
    });

    it.each([
        [""],
        ["   "],
        ["12"],
        ["12 13 14"],
        ["a b"],
        ["12 -3"],
        ["1 2 0 5"],
        ["1 2 5 -1"],
        ["1 2 3 4 5"],
        ["1e999 2"],
        [null],
        [42],
    ])("refuses %j", (text) => {
        expect(parseCoordinates(text)).toBeNull();
    });
});

describe("framesOf, withFrame, imagesOf", () => {
    const rect = (image, extra = {}) => ({
        image,
        width: 100,
        height: 200,
        shape: "rect",
        x: 1,
        y: 2,
        w: 3,
        h: 4,
        ...extra,
    });
    const point = { ...rect("a"), shape: "point" };

    it("reads a single shape and a list of frames the same way", () => {
        expect(framesOf(point)).toEqual([point]);
        expect(framesOf(rect("a"))).toEqual([rect("a")]);
        expect(framesOf({ frames: [rect("a"), rect("b")] })).toEqual([
            rect("a"),
            rect("b"),
        ]);
    });

    it.each([
        [null],
        [undefined],
        [{ shape: "none" }],
        [[]],
        ["x"],
        [{ frames: [] }],
        [{ frames: "x" }],
        [{ frames: [{ shape: "none" }, null] }],
    ])("finds no frame in %j", (value) => {
        expect(framesOf(value)).toEqual([]);
    });

    it("builds the value of a list: nothing, the lone frame plain, several as frames", () => {
        expect(valueOf([])).toBeNull();
        expect(valueOf([point])).toBe(point);
        expect(valueOf([point, rect("a")])).toEqual({
            frames: [point, rect("a")],
        });
    });

    it("adds a frame last, several per image, a point and a rectangle mixed", () => {
        const first = withFrame(null, rect("a"));
        expect(first).toEqual(rect("a"));
        const second = withFrame(first, rect("a", { x: 50 }));
        expect(second.frames.map((f) => [f.image, f.x])).toEqual([
            ["a", 1],
            ["a", 50],
        ]);
        expect(withFrame(point, rect("b")).frames).toEqual([point, rect("b")]);
    });

    it("removes, moves and keeps a frame by its index", () => {
        const three = { frames: [rect("a"), rect("b"), rect("c")] };
        expect(withoutFrame(three, 1).frames.map((f) => f.image)).toEqual([
            "a",
            "c",
        ]);
        expect(withoutFrame({ frames: [rect("a"), rect("b")] }, 0)).toEqual(
            rect("b"),
        );
        expect(withoutFrame(rect("a"), 0)).toBeNull();
        expect(
            movedFrame(three, 2, rect("z")).frames.map((f) => f.image),
        ).toEqual(["a", "b", "z"]);
        expect(movedFrame(three, 9, rect("z")).frames).toHaveLength(4);
        expect(onlyFrame(three, 1)).toEqual(rect("b"));
        expect(onlyFrame(three, 5)).toBeNull();
    });

    it("lists the images the frames sit on once", () => {
        expect(imagesOf({ frames: [rect("a"), rect("b"), rect("a")] })).toEqual(
            ["a", "b"],
        );
        expect(imagesOf(null)).toEqual([]);
    });
});
