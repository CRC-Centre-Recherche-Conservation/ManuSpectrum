import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({ default: { translations: {} } }));

import {
    DEFAULT_OPACITY,
    OVERLAY_WIDTH,
    chosenImage,
    clampOpacity,
    frameCoordinateGesture,
    frameGesture,
    imagesOfRow,
    mapOffered,
    mapRefusalText,
    overlayOf,
} from "./map-overlay";

const FRAME = {
    image: "https://iiif.test/image/1",
    width: 4429,
    height: 6074,
    zoom: 5,
};
const PAGE = { label: "f. 31v", folio: "31v", service: FRAME.image };
const UNIT = 2 ** FRAME.zoom;
const latlng = (x, y) => ({ lat: -y / UNIT, lng: x / UNIT });

const file = (id, nature = "image", name = `${id}.png`) => ({
    id,
    name,
    nature,
});
const rect = (image, x = 100, y = 200, w = 300, h = 400) => ({
    image,
    width: FRAME.width,
    height: FRAME.height,
    shape: "rect",
    x,
    y,
    w,
    h,
});
const imaging = (extra = {}, cells = {}) => ({
    id: "a",
    kind: "imaging",
    state: "ready",
    placement: "to_place",
    cells: { code: { value: "MA-1" }, ...cells },
    files: [file("f1"), file("f2"), file("t1", "table")],
    ...extra,
});
const CANVAS_OF = {
    "https://iiif.test/image/1": "https://iiif.test/canvas/1",
    "https://iiif.test/image/2": "https://iiif.test/canvas/2",
};
const framed = (...frames) =>
    imaging(
        { frame_pages: frames.map((frame) => CANVAS_OF[frame.image] || null) },
        { position: { value: { frames } } },
    );
const urlOf = vi.fn((id, width) => `/preview/${id}?w=${width}`);

describe("imagesOfRow", () => {
    it("lists the image files that carry an id, in order", () => {
        expect(
            imagesOfRow(
                imaging({
                    files: [
                        file("f1"),
                        file("t1", "table"),
                        { nature: "image", name: "x.png" },
                        file("f2"),
                    ],
                }),
            ),
        ).toEqual([
            { id: "f1", name: "f1.png" },
            { id: "f2", name: "f2.png" },
        ]);
        expect(imagesOfRow(null)).toEqual([]);
        expect(imagesOfRow({})).toEqual([]);
    });
});

describe("mapOffered", () => {
    it("is for an imaging row with an image that can be placed", () => {
        expect(mapOffered(imaging())).toBe(true);
    });

    it("is refused for a point row, a row without image, a closed row", () => {
        expect(mapOffered(imaging({ kind: "point" }))).toBe(false);
        expect(mapOffered(imaging({ files: [file("t1", "table")] }))).toBe(
            false,
        );
        expect(mapOffered(imaging({ state: "written" }))).toBe(false);
        expect(mapOffered(null)).toBe(false);
    });
});

describe("chosenImage", () => {
    it("keeps the choice that is one of the row's images, else the first", () => {
        expect(chosenImage(imaging(), "f2")).toBe("f2");
        expect(chosenImage(imaging(), "other")).toBe("f1");
        expect(chosenImage(imaging(), null)).toBe("f1");
        expect(chosenImage(imaging({ files: [] }), "f1")).toBeNull();
    });
});

describe("clampOpacity", () => {
    it("reads a number or a numeric string within 0..1", () => {
        expect(clampOpacity(0.25)).toBe(0.25);
        expect(clampOpacity("0.4")).toBe(0.4);
        expect(clampOpacity(7)).toBe(1);
        expect(clampOpacity(-1)).toBe(0);
        expect(clampOpacity("x")).toBe(DEFAULT_OPACITY);
        expect(clampOpacity(undefined)).toBe(DEFAULT_OPACITY);
    });
});

describe("overlayOf", () => {
    const ask = (row, extra = {}) =>
        overlayOf({
            row,
            frame: FRAME,
            page: CANVAS_OF[FRAME.image],
            choice: null,
            urlOf,
            ...extra,
        });

    it("lays the chosen image from the preview route at 1024 in the frame of the page", () => {
        const found = ask(framed(rect(FRAME.image)), { choice: "f2" });
        expect(OVERLAY_WIDTH).toBe(1024);
        expect(urlOf).toHaveBeenLastCalledWith("f2", 1024);
        expect(found.url).toBe("/preview/f2?w=1024");
        expect(found.bounds).toEqual([
            [-600 / UNIT, 100 / UNIT],
            [-200 / UNIT, 400 / UNIT],
        ]);
    });

    it("uses only the frame of the page shown", () => {
        const row = framed(
            rect("https://iiif.test/image/2", 1, 1, 5, 5),
            rect(FRAME.image),
        );
        expect(ask(row).bounds[0][1]).toBe(100 / UNIT);
    });

    it("is null without a frame on the page, without an image, without a layer frame", () => {
        expect(ask(imaging())).toBeNull();
        expect(ask(framed(rect("https://iiif.test/image/2")))).toBeNull();
        expect(ask(framed(rect(FRAME.image)), { frame: null })).toBeNull();
        expect(ask(framed(rect(FRAME.image)), { page: null })).toBeNull();
        expect(ask({ ...framed(rect(FRAME.image)), files: [] })).toBeNull();
    });

    it("never builds an address of its own", () => {
        const only = vi.fn(() => "/preview/x?w=1024");
        const found = ask(framed(rect(FRAME.image)), { urlOf: only });
        expect(only).toHaveBeenCalledTimes(1);
        expect(found.url).toBe("/preview/x?w=1024");
    });
});

describe("frameGesture", () => {
    const draw = (row, extra = {}) =>
        frameGesture({
            row,
            page: PAGE,
            frame: FRAME,
            a: latlng(300, 900),
            b: latlng(500, 400),
            ...extra,
        });

    it("sends the rectangle as the frame of the page, with the page's folio", () => {
        const result = draw(imaging());
        expect(result.kind).toBe("zone");
        expect(result.items).toEqual([
            {
                row: "a",
                position: rect(FRAME.image, 300, 400, 200, 500),
                folio: "31v",
            },
        ]);
    });

    it("adds the frame to the positions of the row in mode multiple", () => {
        const other = rect("https://iiif.test/image/2", 5, 6, 7, 8);
        const result = draw(framed(other, rect(FRAME.image)), {
            mode: "multiple",
        });
        expect(result.items[0].position.frames).toEqual([
            other,
            rect(FRAME.image),
            rect(FRAME.image, 300, 400, 200, 500),
        ]);
    });

    it("refuses a row that offers no map, a click, a page not ready", () => {
        expect(draw(imaging({ kind: "point" })).refusal).toBe("map_no_image");
        expect(draw(imaging({ files: [] })).refusal).toBe("map_no_image");
        expect(draw(null).refusal).toBe("no_row");
        expect(draw(imaging(), { b: latlng(300, 900) }).refusal).toBe(
            "no_area",
        );
        expect(draw(imaging(), { frame: null }).refusal).toBe("not_ready");
    });
});

describe("frameCoordinateGesture", () => {
    const type = (text, row = imaging()) =>
        frameCoordinateGesture({ row, page: PAGE, frame: FRAME, text });

    it("sends `x y w h` as the frame, like a drawn one", () => {
        const result = type("300 400 200 500");
        expect(result.items).toEqual([
            {
                row: "a",
                position: rect(FRAME.image, 300, 400, 200, 500),
                folio: "31v",
            },
        ]);
    });

    it("refuses a point, a frame outside the image, a row without image", () => {
        expect(type("300 400").refusal).toBe("bad_coordinates");
        expect(type("nonsense").refusal).toBe("bad_coordinates");
        expect(type("4000 400 600 500").refusal).toBe("outside");
        expect(type("1 1 5 5", imaging({ files: [] })).refusal).toBe(
            "map_no_image",
        );
    });
});

describe("mapRefusalText", () => {
    it("words its own refusals and falls back to the gestures'", () => {
        expect(mapRefusalText("map_no_image")).toBe(
            "This measurement has no image to overlay on the page.",
        );
        expect(mapRefusalText("outside")).toBe(
            "That place is outside the image.",
        );
        expect(mapRefusalText("zzz")).toBe("");
    });
});

describe("the selected position of the row", () => {
    const HERE = { ...PAGE, canvas: CANVAS_OF[FRAME.image] };
    const first = rect(FRAME.image, 100, 200, 300, 400);
    const second = rect(FRAME.image, 1000, 1200, 300, 400);
    const elsewhere = rect("https://iiif.test/image/2", 5, 6, 7, 8);
    const draw = (row, extra = {}) =>
        frameGesture({
            row,
            page: HERE,
            frame: FRAME,
            a: latlng(2000, 2400),
            b: latlng(2300, 2800),
            mode: "multiple",
            ...extra,
        });

    it("adjusts the selected rectangle of the page shown instead of adding one", () => {
        const result = draw(framed(first, second), { selected: 1 });
        expect(result).toMatchObject({ action: "move", index: 1, count: 2 });
        const frames = result.items[0].position.frames;
        expect(frames[0]).toEqual(first);
        expect(frames[1]).toMatchObject({ shape: "rect", x: 2000, y: 2400 });
    });

    it("adds when nothing is selected, or the selected position is on another page", () => {
        expect(draw(framed(first, second)).action).toBe("add");
        expect(draw(framed(first, elsewhere), { selected: 1 }).action).toBe(
            "add",
        );
    });

    it("adds when the selected position is a point", () => {
        const point = { ...first, shape: "point" };
        expect(draw(framed(first, point), { selected: 1 }).action).toBe("add");
    });

    it("leaves a move already armed alone", () => {
        const result = draw(framed(first, second), { selected: 1, moving: 0 });
        expect(result).toMatchObject({ action: "move", index: 0 });
    });

    it("adjusts a typed frame the same way", () => {
        const result = frameCoordinateGesture({
            row: framed(first, second),
            page: HERE,
            frame: FRAME,
            text: "10 20 30 40",
            mode: "multiple",
            selected: 0,
        });
        expect(result).toMatchObject({ action: "move", index: 0 });
    });

    it("lays the selected rectangle of the page, not the first", () => {
        const found = overlayOf({
            row: framed(first, second),
            frame: FRAME,
            page: HERE.canvas,
            choice: null,
            urlOf,
            selected: 1,
        });
        expect(found.bounds[0][1]).toBe(1000 / UNIT);
        const unselected = overlayOf({
            row: framed(first, second),
            frame: FRAME,
            page: HERE.canvas,
            choice: null,
            urlOf,
        });
        expect(unselected.bounds[0][1]).toBe(100 / UNIT);
    });
});
