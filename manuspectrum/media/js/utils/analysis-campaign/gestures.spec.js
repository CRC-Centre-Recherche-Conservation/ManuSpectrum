import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import {
    arrowTarget,
    coordinateGesture,
    countsText,
    dropGone,
    findLayer,
    foreignRows,
    foreignText,
    groupLabel,
    liveText,
    noneForeignGesture,
    noneGesture,
    placeable,
    pointGesture,
    pushUndo,
    readOnlyZone,
    refusalText,
    rowLine,
    shortcutOf,
    snapshot,
    stateText,
    toleranceOf,
    validateGesture,
    zoneGesture,
    zonesToCheck,
} from "./gestures";

const FRAME = {
    image: "https://iiif.test/image/1",
    width: 4429,
    height: 6074,
    zoom: 5,
};
const PAGE = {
    canvas: "c1",
    label: "f. 31v",
    folio: "31v",
    service: FRAME.image,
};
const BARE_PAGE = {
    canvas: "c3",
    label: "f. 33r",
    folio: "33r",
    service: null,
    placeable: false,
    reason: "no_service",
};
const OTHER_PAGE = {
    canvas: "c2",
    label: "f. 32r",
    folio: "32r",
    service: "https://iiif.test/image/2",
    placeable: true,
    reason: null,
};
const PAGES = [
    { ...PAGE, placeable: true, reason: null },
    OTHER_PAGE,
    BARE_PAGE,
];
const UNIT = 2 ** FRAME.zoom;

const cell = (value, degree = "typed", source = "typed") => ({
    value,
    degree,
    source,
});
const row = (id, cells = {}, extra = {}) => ({
    id,
    state: "draft",
    placement: "to_place",
    page: PAGE.canvas,
    page_by: "image",
    cells: { code: cell(`code-${id}`), ...cells },
    ...extra,
});
const point = (x, y) => ({
    image: FRAME.image,
    width: FRAME.width,
    height: FRAME.height,
    shape: "point",
    x,
    y,
});
const placed = (id, x, y, extra = {}) =>
    row(id, { position: cell(point(x, y)) }, { placement: "placed", ...extra });
const latlng = (x, y) => ({ lat: -y / UNIT, lng: x / UNIT });

describe("placeable", () => {
    it("is false for a stored or a written row, true otherwise", () => {
        expect(placeable(row("a"))).toBe(true);
        expect(placeable(row("a", {}, { placement: "stored" }))).toBe(false);
        for (const state of ["written", "kept", "undone"]) {
            expect(placeable(row("a", {}, { state }))).toBe(false);
        }
        expect(placeable(null)).toBe(false);
    });
});

describe("toleranceOf", () => {
    it("is the screen distance in pixels of the served image at the map zoom", () => {
        expect(toleranceOf(FRAME, 5, 10)).toBe(10);
        expect(toleranceOf(FRAME, 3, 10)).toBe(40);
        expect(toleranceOf(FRAME, 6, 10)).toBe(5);
    });
});

describe("a point on an imaging row that holds frames", () => {
    const frame = (x) => ({
        image: FRAME.image,
        width: FRAME.width,
        height: FRAME.height,
        shape: "rect",
        x,
        y: 10,
        w: 100,
        h: 100,
    });
    const imaging = row(
        "i",
        { position: cell({ frames: [frame(5), frame(500)] }) },
        { kind: "imaging", placement: "placed" },
    );

    it("is refused with a sentence, by click and by typed coordinates, and keeps the frames", () => {
        const click = pointGesture({
            rows: [imaging],
            row: imaging,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: latlng(320, 640),
            zoom: 5,
        });
        expect(click).toEqual({ refusal: "frames_held" });
        expect(
            coordinateGesture({
                row: imaging,
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                text: "320 640",
            }),
        ).toEqual({ refusal: "frames_held" });
        expect(refusalText("frames_held")).toMatch(/frames/);
    });

    it("still takes a zone, and a point on an imaging row without frame", () => {
        const bare = row("b", {}, { kind: "imaging" });
        expect(
            pointGesture({
                rows: [bare],
                row: bare,
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                latlng: latlng(320, 640),
                zoom: 5,
            }).kind,
        ).toBe("point");
    });
});

describe("pointGesture", () => {
    const ask = (rows, at, extra = {}) =>
        pointGesture({
            rows,
            row: rows[0],
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
            ...extra,
        });

    it("places the row at the clicked pixel, and types its folio from the page", () => {
        const result = ask([row("a")], latlng(320, 640));
        expect(result.kind).toBe("point");
        expect(result.items).toEqual([
            {
                row: "a",
                position: {
                    image: FRAME.image,
                    width: 4429,
                    height: 6074,
                    shape: "point",
                    x: 320,
                    y: 640,
                },
                folio: "31v",
            },
        ]);
    });

    it("leaves the folio alone when the row has one or the page gives none", () => {
        const withFolio = row("a", { folio: cell("12r") });
        expect(ask([withFolio], latlng(1, 1)).items[0]).not.toHaveProperty(
            "folio",
        );
        const noKey = pointGesture({
            rows: [row("a")],
            row: row("a"),
            page: { ...PAGE, folio: null },
            frame: FRAME,
            latlng: latlng(1, 1),
            zoom: 5,
        });
        expect(noKey.items[0]).not.toHaveProperty("folio");
    });

    it("refuses a click outside the image, before the frame is known, or on a row that cannot be placed", () => {
        expect(ask([row("a")], latlng(-5, 10)).refusal).toBe("outside");
        expect(ask([row("a")], latlng(10, 99999)).refusal).toBe("outside");
        expect(ask([row("a")], latlng(10, 10), { frame: null }).refusal).toBe(
            "not_ready",
        );
        const stored = row("a", {}, { placement: "stored" });
        expect(ask([stored], latlng(10, 10)).refusal).toBe("not_placeable");
        expect(ask([row("a")], latlng(10, 10), { row: null }).refusal).toBe(
            "no_row",
        );
    });

    it("declares the same place on a click within the tolerance of a placed point (D4)", () => {
        const target = row(
            "b",
            { code: cell("PT-B"), position: cell(point(320, 640)) },
            { placement: "placed" },
        );
        const result = ask([row("a"), target], latlng(325, 644));
        expect(result.kind).toBe("same");
        expect(result.target).toBe("b");
        expect(result.name).toBe("PT-B");
        expect(result.items).toEqual([
            {
                row: "a",
                position: point(320, 640),
                point: "PT-B",
                folio: "31v",
            },
            { row: "b", point: "PT-B" },
        ]);
    });

    it("takes the target's own point name and does not rewrite it", () => {
        const target = row(
            "b",
            {
                point: cell("P03"),
                position: cell(point(320, 640)),
            },
            { placement: "placed" },
        );
        const result = ask([row("a"), target], latlng(320, 640));
        expect(result.items.map((item) => item.row)).toEqual(["a"]);
        expect(result.items[0].point).toBe("P03");
    });

    it("places a new point when the click is farther than the tolerance", () => {
        const target = placed("b", 320, 640);
        const result = ask([row("a"), target], latlng(360, 640));
        expect(result.kind).toBe("point");
    });

    it("ignores a point still to check, one on another page and the row's own point", () => {
        const toCheck = row(
            "b",
            { position: cell(point(320, 640), "read", "annotations") },
            { placement: "to_check" },
        );
        const elsewhere = placed("c", 320, 640, { page: "c2" });
        const own = placed("a", 320, 640);
        expect(ask([row("a"), toCheck, elsewhere], latlng(320, 640)).kind).toBe(
            "point",
        );
        expect(ask([own], latlng(320, 640)).kind).toBe("point");
    });

    it("refuses a same place whose target has neither a point nor a code", () => {
        const target = placed("b", 320, 640);
        target.cells.code = cell("");
        const result = ask([row("a"), target], latlng(320, 640));
        expect(result.refusal).toBe("no_name");
    });

    it("measures a point on the position's own frame (annotated image of another size)", () => {
        const target = row(
            "b",
            {
                code: cell("PT-B"),
                position: cell({
                    ...point(100, 200),
                    width: 729,
                    height: 1000,
                }),
            },
            { placement: "placed" },
        );
        const x = (100 * FRAME.width) / 729;
        const y = (200 * FRAME.height) / 1000;
        const result = ask([row("a"), target], latlng(x, y));
        expect(result.kind).toBe("same");
    });
});

describe("a stored Analysis of the run (D4)", () => {
    const stored = (extra = {}) =>
        row(
            "s",
            { code: cell("PT-S"), folio: cell("31v") },
            {
                placement: "stored",
                analysis_id: "an-1",
                stored_position: point(700, 800),
                ...extra,
            },
        );
    const ask = (rows, at, extra = {}) =>
        pointGesture({
            rows,
            row: rows[0],
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
            ...extra,
        });

    it("is the target of a click on its zone centre: the row takes its place, the stored row is left alone", () => {
        const result = ask([row("a"), stored()], latlng(703, 802));
        expect(result.kind).toBe("same");
        expect(result.target).toBe("s");
        expect(result.items).toEqual([
            {
                row: "a",
                position: point(700, 800),
                point: "PT-S",
                folio: "31v",
            },
        ]);
    });

    it("is not a target on another page", () => {
        const result = ask(
            [row("a"), stored({ page: "c2" })],
            latlng(703, 802),
        );
        expect(result.kind).toBe("point");
    });

    it("is a target only when its zone is drawn on the page's own image", () => {
        const result = ask(
            [row("a"), stored({ page_by: "folio" })],
            latlng(703, 802),
        );
        expect(result.kind).toBe("point");
    });

    it("keeps the image of its zone for the row it is shared with", () => {
        const result = ask([row("a"), stored()], latlng(703, 802));
        expect(result.items[0].position.image).toBe(FRAME.image);
    });

    it("takes the folio of its target for the row, so both name one spot", () => {
        const target = row(
            "b",
            {
                code: cell("PT-B"),
                folio: cell("32r"),
                position: cell(point(320, 640)),
            },
            { placement: "placed" },
        );
        const result = ask([row("a"), target], latlng(320, 640));
        expect(result.items[0].folio).toBe("32r");
    });
});

describe("a point of an analysis that is not a row of the run", () => {
    const ZONE_NODE = "zone-node";
    const features = [
        {
            resourceId: "foreign",
            nodeId: ZONE_NODE,
            latlng: { lat: -640 / UNIT, lng: 320 / UNIT },
        },
    ];
    const ask = (rows, at, extra = {}) =>
        pointGesture({
            rows,
            row: rows[0],
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
            features,
            zoneNode: ZONE_NODE,
            ...extra,
        });

    it("refuses a click that lands on it", () => {
        expect(ask([row("a")], latlng(322, 641)).refusal).toBe(
            "other_analysis",
        );
    });

    it("lets a click through that is farther, or on the point of an analysis of the run", () => {
        expect(ask([row("a")], latlng(360, 640)).kind).toBe("point");
        const ours = row("o", {}, { analysis_id: "foreign" });
        expect(ask([row("a"), ours], latlng(322, 641)).kind).toBe("point");
    });

    it("lets a click through on the point of a record of another node (a Sample, an Interpretation)", () => {
        const sample = [{ ...features[0], nodeId: "sample-node" }];
        expect(
            ask([row("a")], latlng(322, 641), { features: sample }).kind,
        ).toBe("point");
        const unnamed = [{ ...features[0], nodeId: undefined }];
        expect(
            ask([row("a")], latlng(322, 641), { features: unnamed }).kind,
        ).toBe("point");
    });

    it("tells nothing apart when the server named no zone node", () => {
        expect(ask([row("a")], latlng(322, 641), { zoneNode: null }).kind).toBe(
            "point",
        );
    });
});

describe("a page without an image service", () => {
    const bare = row("a", {}, { page: "c3" });

    it("refuses every gesture on a row of that page, with the page's reason", () => {
        const base = {
            rows: [bare],
            row: bare,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
        };
        const results = [
            pointGesture({ ...base, latlng: latlng(5, 5), zoom: 5 }),
            zoneGesture({ ...base, a: latlng(5, 5), b: latlng(50, 50) }),
            coordinateGesture({ ...base, text: "5 5" }),
        ];
        for (const result of results) {
            expect(result).toEqual({
                refusal: "no_image",
                reason: "no_service",
            });
        }
        expect(refusalText("no_image", "no_service")).toMatch(
            /no image service/,
        );
        expect(refusalText("no_image")).toMatch(/no image to place/);
    });
});

describe("zoneGesture", () => {
    const ask = (a, b, extra = {}) =>
        zoneGesture({
            row: row("a"),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            a,
            b,
            ...extra,
        });

    it("writes the normalised rectangle, whatever the drag direction", () => {
        const result = ask(latlng(500, 900), latlng(300, 400));
        expect(result.kind).toBe("zone");
        expect(result.items[0].position).toEqual({
            image: FRAME.image,
            width: 4429,
            height: 6074,
            shape: "rect",
            x: 300,
            y: 400,
            w: 200,
            h: 500,
        });
        expect(result.items[0].folio).toBe("31v");
    });

    it("clamps a corner dragged off the image", () => {
        const result = ask(latlng(4000, 5000), latlng(9000, 9000));
        expect(result.items[0].position).toMatchObject({
            x: 4000,
            y: 5000,
            w: 429,
            h: 1074,
        });
    });

    it("refuses a rectangle without area and an unknown frame", () => {
        expect(ask(latlng(10, 10), latlng(10, 10)).refusal).toBe("no_area");
        expect(
            ask(latlng(10, 10), latlng(20, 20), { frame: null }).refusal,
        ).toBe("not_ready");
        expect(
            ask(latlng(10, 10), latlng(20, 20), {
                row: row("a", {}, { placement: "stored" }),
            }).refusal,
        ).toBe("not_placeable");
    });
});

describe("a row placed on another page", () => {
    const there = {
        ...point(10, 10),
        image: "https://iiif.test/image/2",
    };
    const away = row(
        "a",
        { position: cell(there) },
        { placement: "placed", page: "c2" },
    );

    it("is never moved by a click, a zone or typed pixels on this page", () => {
        const base = {
            rows: [away],
            row: away,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
        };
        expect(
            pointGesture({ ...base, latlng: latlng(50, 50), zoom: 5 }).refusal,
        ).toBe("elsewhere");
        expect(
            zoneGesture({
                ...base,
                a: latlng(10, 10),
                b: latlng(90, 90),
            }).refusal,
        ).toBe("elsewhere");
        expect(coordinateGesture({ ...base, text: "10 10" }).refusal).toBe(
            "elsewhere",
        );
    });

    it("is told apart by the page the server names, never by the spelling of the image", () => {
        const spelled = placed("a", 10, 10);
        spelled.cells.position.value.image = `${FRAME.image}/info.json`;
        expect(
            pointGesture({
                rows: [spelled],
                row: spelled,
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                latlng: latlng(50, 50),
                zoom: 5,
            }).kind,
        ).toBe("point");
    });

    it("moves on its own page", () => {
        const mine = placed("a", 10, 10);
        expect(
            pointGesture({
                rows: [mine],
                row: mine,
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                latlng: latlng(50, 50),
                zoom: 5,
            }).kind,
        ).toBe("point");
    });

    it("is refused on this page for a row to place, to check or decided, whose page is another", () => {
        const base = { page: PAGE, pages: PAGES, frame: FRAME };
        const toCheck = row(
            "b",
            { position: cell(there, "read", "annotations") },
            { placement: "to_check", page: "c2" },
        );
        const toPlace = row("c", {}, { page: "c2", page_by: "folio" });
        for (const other of [toCheck, toPlace]) {
            expect(
                pointGesture({
                    ...base,
                    rows: [other],
                    row: other,
                    latlng: latlng(50, 50),
                    zoom: 5,
                }).refusal,
            ).toBe("other_page");
            expect(
                coordinateGesture({
                    ...base,
                    rows: [other],
                    row: other,
                    text: "10 10",
                }).refusal,
            ).toBe("other_page");
        }
        expect(refusalText("other_page")).toMatch(/another page/);
    });

    it("is placed anywhere when it sits on no page", () => {
        const loose = row("d", {}, { page: null, page_by: null });
        expect(
            pointGesture({
                rows: [loose],
                row: loose,
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                latlng: latlng(50, 50),
                zoom: 5,
            }).kind,
        ).toBe("point");
    });
});

describe("noneGesture", () => {
    it("decides « no position » for a placeable row only", () => {
        expect(noneGesture({ row: row("a") }).items).toEqual([
            { row: "a", position: { shape: "none" } },
        ]);
        expect(
            noneGesture({ row: row("a", {}, { placement: "stored" }) }).refusal,
        ).toBe("not_placeable");
        expect(noneGesture({ row: null }).refusal).toBe("no_row");
    });
});

describe("validateGesture", () => {
    it("confirms the rows of the page that are to check, and only those", () => {
        const rows = [
            row("a", {}, { placement: "to_check" }),
            row("b", {}, { placement: "placed" }),
            row("c", {}, { placement: "to_check", state: "written" }),
            row("d", {}, { placement: "to_check" }),
        ];
        const result = validateGesture({ rows });
        expect(result.kind).toBe("validate");
        expect(result.items).toEqual([
            { row: "a", confirm: true },
            { row: "d", confirm: true },
        ]);
        expect(result).not.toHaveProperty("zones");
    });

    it("confirms the component zones of the page too, and may confirm nothing else", () => {
        const zones = [
            { key: "31v|initial", canvas: "c1", confirmed: false, by: "image" },
            { key: "31v|border", canvas: "c1", confirmed: true, by: "image" },
            { key: "32r|initial", canvas: "c2", confirmed: false, by: "image" },
        ];
        const result = validateGesture({ rows: [], zones, page: PAGE });
        expect(result).toEqual({
            kind: "validate",
            items: [],
            zones: { "31v|initial": true },
        });
        expect(zonesToCheck(zones, PAGE).map((z) => z.key)).toEqual([
            "31v|initial",
        ]);
        expect(zonesToCheck(zones, null)).toEqual([]);
    });

    it("refuses a position drawn on another image than the page's, naming its row: nothing is confirmed", () => {
        const far = row(
            "a",
            { code: cell("PT-FAR") },
            { placement: "to_check", page_by: "folio" },
        );
        const near = row("b", {}, { placement: "to_check" });
        const result = validateGesture({ rows: [near, far] });
        expect(result.refusal).toBe("foreign_image");
        expect(result.names).toBe("PT-FAR");
        expect(refusalText("foreign_image", null, result.names)).toBe(
            "PT-FAR: drawn on another image than this page's. Place again on this page, then validate.",
        );
    });

    it("leaves a zone drawn on another image out: the page's other rows still validate", () => {
        const near = row("b", {}, { placement: "to_check" });
        const zones = [
            { key: "k", canvas: "c1", confirmed: false, by: "folio" },
            { key: "j", canvas: "c1", confirmed: false, by: "image" },
        ];
        expect(zonesToCheck(zones, PAGE).map((z) => z.key)).toEqual(["j"]);
        expect(validateGesture({ rows: [near], zones, page: PAGE })).toEqual({
            kind: "validate",
            items: [{ row: "b", confirm: true }],
            zones: { j: true },
        });
        const alone = [zones[0]];
        expect(
            validateGesture({ rows: [], zones: alone, page: PAGE }).refusal,
        ).toBe("nothing_to_validate");
    });

    it("sends one entry for the zones that share a key", () => {
        const zones = [
            { key: "k", canvas: "c1", confirmed: false, by: "image" },
            { key: "k", canvas: "c1", confirmed: false, by: "image" },
        ];
        expect(validateGesture({ rows: [], zones, page: PAGE }).zones).toEqual({
            k: true,
        });
    });

    it("refuses when nothing is to check", () => {
        expect(validateGesture({ rows: [row("a")] }).refusal).toBe(
            "nothing_to_validate",
        );
    });
});

describe("coordinateGesture", () => {
    const ask = (text, extra = {}) =>
        coordinateGesture({
            row: row("a"),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            text,
            ...extra,
        });

    it("places a point from `x y`", () => {
        const result = ask("100 200");
        expect(result.kind).toBe("point");
        expect(result.items[0].position).toEqual(point(100, 200));
    });

    it("places a zone from `x y w h`", () => {
        const result = ask("100, 200, 30, 40");
        expect(result.kind).toBe("zone");
        expect(result.items[0].position).toMatchObject({
            shape: "rect",
            x: 100,
            y: 200,
            w: 30,
            h: 40,
        });
    });

    it("refuses what does not parse and what lies outside the image", () => {
        expect(ask("abc").refusal).toBe("bad_coordinates");
        expect(ask("1 2 3").refusal).toBe("bad_coordinates");
        expect(ask("5000 10").refusal).toBe("outside");
        expect(ask("4400 10 100 10").refusal).toBe("outside");
        expect(ask("10 10", { frame: null }).refusal).toBe("not_ready");
    });
});

describe("snapshot, pushUndo, dropGone", () => {
    it("restores the typed values the gesture replaced and takes away the ones it added", () => {
        const before = [
            row("a", {
                position: cell(point(1, 2)),
                point: cell("P1"),
            }),
            row("b", {
                position: cell(point(3, 4), "read", "annotations"),
            }),
            row("c", {}),
        ];
        const items = [
            { row: "a", position: point(9, 9), point: "P2", folio: "31v" },
            { row: "b", position: { shape: "none" } },
            { row: "c", confirm: true },
        ];
        const entry = snapshot(before, items, "Placed");
        expect(entry.label).toBe("Placed");
        expect(entry.rows).toEqual(["a", "b", "c"]);
        expect(entry.items).toEqual([
            { row: "a", position: point(1, 2), point: "P1", folio: null },
            { row: "b", position: null },
            { row: "c", position: null },
        ]);
    });

    it("takes a checked component zone back by unchecking it", () => {
        const entry = snapshot([], [], "Validated", { k: true });
        expect(entry.zones).toEqual({ k: false });
        expect(snapshot([], [], "x")).not.toHaveProperty("zones");
    });

    it("keeps the last entries only and drops those of rows that are gone", () => {
        let stack = [];
        for (let n = 0; n < 5; n += 1) {
            stack = pushUndo(
                stack,
                { label: `e${n}`, rows: [`r${n}`], items: [] },
                3,
            );
        }
        expect(stack.map((entry) => entry.label)).toEqual(["e2", "e3", "e4"]);
        expect(
            dropGone(stack, new Set(["r2", "r4"])).map((e) => e.label),
        ).toEqual(["e2", "e4"]);
    });
});

describe("shortcutOf", () => {
    const event = (key, extra = {}) => ({
        key,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        target: { tagName: "DIV" },
        ...extra,
    });

    it("maps P, Z, N and V, in either case", () => {
        expect(shortcutOf(event("p"))).toBe("point");
        expect(shortcutOf(event("Z"))).toBe("zone");
        expect(shortcutOf(event("n"))).toBe("none");
        expect(shortcutOf(event("v"))).toBe("validate");
        expect(shortcutOf(event("x"))).toBeNull();
    });

    it("ignores a modified key and a key typed in a field", () => {
        expect(shortcutOf(event("p", { ctrlKey: true }))).toBeNull();
        expect(shortcutOf(event("p", { metaKey: true }))).toBeNull();
        expect(shortcutOf(event("p", { altKey: true }))).toBeNull();
        for (const tagName of ["INPUT", "TEXTAREA", "SELECT"]) {
            expect(shortcutOf(event("p", { target: { tagName } }))).toBeNull();
        }
        expect(
            shortcutOf(
                event("p", {
                    target: { tagName: "DIV", isContentEditable: true },
                }),
            ),
        ).toBeNull();
    });
});

describe("arrowTarget", () => {
    const order = ["a", "b", "c"];

    it("moves through the list and stops at its ends", () => {
        expect(arrowTarget(order, "a", "ArrowDown")).toBe("b");
        expect(arrowTarget(order, "c", "ArrowDown")).toBe("c");
        expect(arrowTarget(order, "b", "ArrowUp")).toBe("a");
        expect(arrowTarget(order, "a", "ArrowUp")).toBe("a");
        expect(arrowTarget(order, "b", "Home")).toBe("a");
        expect(arrowTarget(order, "b", "End")).toBe("c");
    });

    it("starts from the first row when none is current, and ignores other keys", () => {
        expect(arrowTarget(order, null, "ArrowDown")).toBe("a");
        expect(arrowTarget(order, "a", "x")).toBeNull();
        expect(arrowTarget([], "a", "ArrowDown")).toBeNull();
    });
});

describe("findLayer", () => {
    it("finds the tile layer of a canvas by its info URL", () => {
        const wanted = { _infoUrl: `${FRAME.image}/info.json` };
        const other = { _infoUrl: "https://iiif.test/image/2/info.json" };
        const map = {
            eachLayer: (visit) => [other, {}, wanted].forEach(visit),
        };
        expect(findLayer(map, FRAME.image)).toBe(wanted);
        expect(findLayer(map, "https://iiif.test/none")).toBeNull();
        expect(findLayer(null, FRAME.image)).toBeNull();
        expect(findLayer(map, null)).toBeNull();
    });
});

describe("readOnlyZone", () => {
    it("makes a drawn zone let the click through to the map", () => {
        const layer = { options: { interactive: true } };
        readOnlyZone({}, layer);
        expect(layer.options.interactive).toBe(false);
    });
});

describe("texts", () => {
    it("words every refusal", () => {
        for (const code of [
            "no_row",
            "not_ready",
            "outside",
            "no_area",
            "not_placeable",
            "no_name",
            "nothing_to_validate",
            "bad_coordinates",
            "elsewhere",
        ]) {
            expect(refusalText(code)).not.toBe("");
        }
        expect(refusalText("other")).toBe("");
    });

    it("says what was placed where", () => {
        const a = row("a");
        expect(
            liveText({ kind: "point", items: [{ row: "a" }] }, a, PAGE),
        ).toBe("code-a placed on f. 31v.");
        expect(liveText({ kind: "zone", items: [{ row: "a" }] }, a, PAGE)).toBe(
            "code-a: zone placed on f. 31v.",
        );
        expect(
            liveText({ kind: "same", name: "PT-B", items: [] }, a, PAGE),
        ).toBe("code-a placed on the same point as PT-B.");
        expect(liveText({ kind: "none", items: [] }, a, PAGE)).toBe(
            "code-a: no position.",
        );
        expect(
            liveText({ kind: "validate", items: [{}, {}] }, null, PAGE),
        ).toBe("2 positions validated on f. 31v.");
        expect(
            liveText(
                { kind: "validate", items: [], zones: { k: true } },
                null,
                PAGE,
            ),
        ).toBe("0 positions validated on f. 31v. 1 zone checked.");
    });
});

describe("the list", () => {
    it("lines a row with its code, the lab hint under it and its state", () => {
        const line = rowLine(
            row(
                "a",
                {
                    word: cell(["Red", "Blue"]),
                    note: cell("seen under the ink"),
                },
                { placement: "to_check" },
            ),
        );
        expect(line).toEqual({
            id: "a",
            code: "code-a",
            hint: "Red, Blue · seen under the ink",
            state: "to_check",
            stateText: "To check",
            placeable: true,
        });
        expect(
            rowLine(row("x", {}, { placement: "to_check", page_by: "folio" }))
                .hint,
        ).toBe("drawn on another image");
        const bare = rowLine(
            row("b", { code: cell("") }, { placement: "stored" }),
        );
        expect(bare).toMatchObject({
            code: "—",
            hint: "",
            state: "stored",
            placeable: false,
        });
    });

    it("words every state", () => {
        expect(
            ["to_place", "placed", "to_check", "none", "stored"].map(stateText),
        ).toEqual([
            "To place",
            "Placed",
            "To check",
            "No position",
            "Zone stored",
        ]);
    });

    it("titles a group by its page, or says the rows sit on none", () => {
        expect(groupLabel({ page: PAGE, label: "f. 31v" })).toBe("f. 31v");
        expect(groupLabel({ page: null, label: "" })).toBe("No folio");
    });

    it("counts what is left to place and to check, saying nothing for zero", () => {
        expect(countsText({ to_place: 3, to_check: 1 })).toBe(
            "3 to place · 1 to check",
        );
        expect(countsText({ to_place: 0, to_check: 2 })).toBe("2 to check");
        expect(countsText({ to_place: 0, to_check: 0 })).toBe("");
    });
});

describe("an imaging row", () => {
    const rect = (image, extra = {}) => ({
        image,
        width: FRAME.width,
        height: FRAME.height,
        shape: "rect",
        x: 1,
        y: 2,
        w: 3,
        h: 4,
        ...extra,
    });
    const OTHER = "https://iiif.test/image/2";
    const CANVAS_OF = {
        [FRAME.image]: PAGE.canvas,
        [OTHER]: OTHER_PAGE.canvas,
    };
    const imaging = (value, extra = {}) => {
        const frames = value && value.frames ? value.frames : [];
        const pages = frames.map((frame) => CANVAS_OF[frame.image] || null);
        return row("i", value ? { position: cell(value) } : {}, {
            kind: "imaging",
            placement: value ? "placed" : "to_place",
            page: pages.find(Boolean) || PAGE.canvas,
            frame_pages: pages,
            ...extra,
        });
    };
    const draw = (target, frame = FRAME, page = PAGE) =>
        zoneGesture({
            row: target,
            page,
            pages: PAGES,
            frame,
            a: latlng(300, 400),
            b: latlng(500, 900),
        });

    it("sends its first rectangle as a list of one frame, with the folio of the page", () => {
        const result = draw(imaging(null));
        expect(result.items[0].position.frames).toHaveLength(1);
        expect(result.items[0].position.frames[0]).toMatchObject({
            image: FRAME.image,
            shape: "rect",
            x: 300,
        });
        expect(result.items[0].folio).toBe("31v");
    });

    it("adds a frame when the page shown holds none, keeping the others, and types no folio then", () => {
        const held = { frames: [rect(OTHER)] };
        const result = draw(imaging(held));
        expect(result.refusal).toBeUndefined();
        const frames = result.items[0].position.frames;
        expect(frames.map((f) => f.image)).toEqual([OTHER, FRAME.image]);
        expect(result.items[0].folio).toBeUndefined();
    });

    it("replaces the frame of the page shown", () => {
        const held = { frames: [rect(FRAME.image), rect(OTHER)] };
        const frames = draw(imaging(held)).items[0].position.frames;
        expect(frames.map((f) => f.image)).toEqual([FRAME.image, OTHER]);
        expect(frames[0].x).toBe(300);
    });

    it("adds typed pixels as a frame too", () => {
        const result = coordinateGesture({
            row: imaging({ frames: [rect(OTHER)] }),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            text: "10 20 30 40",
        });
        expect(result.kind).toBe("zone");
        expect(result.items[0].position.frames).toHaveLength(2);
    });

    const click = (target, others = [], at = latlng(50, 50)) =>
        pointGesture({
            rows: [target, ...others],
            row: target,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
        });

    it("keeps a point as a point and refuses it on another page than its frames", () => {
        const held = imaging({ frames: [rect(OTHER)] });
        expect(click(held).refusal).toBe("elsewhere");
    });

    it("refuses a point on a page that holds one of its frames: it would replace them all", () => {
        const held = imaging({ frames: [rect(OTHER), rect(FRAME.image)] });
        expect(click(held).refusal).toBe("frames_held");
    });

    it("undoes by putting the typed value back", () => {
        const held = imaging({ frames: [rect(OTHER)] });
        const result = draw(held);
        const entry = snapshot([held], result.items, "x");
        expect(entry.items[0].position).toEqual({ frames: [rect(OTHER)] });
    });

    it("leaves a point row's rectangle a single shape", () => {
        const result = zoneGesture({
            row: row("a"),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            a: latlng(300, 400),
            b: latlng(500, 900),
        });
        expect(result.items[0].position.shape).toBe("rect");
        expect(result.items[0].position.frames).toBeUndefined();
    });

    it("sees the points of the other rows", () => {
        const result = click(
            imaging(null),
            [placed("o", 100, 100)],
            latlng(102, 100),
        );
        expect(result.kind).toBe("same");
    });

    it("sees a point of another row through the frame the server lays on the page shown, not through one laid elsewhere", () => {
        const spot = (image, x) => ({ ...point(x, 100), image });
        const other = row(
            "o",
            {
                position: cell({
                    frames: [spot(OTHER, 100), spot(FRAME.image, 900)],
                }),
            },
            {
                placement: "placed",
                frame_pages: [OTHER_PAGE.canvas, PAGE.canvas],
            },
        );
        const target = imaging(null);
        const near = (x) => click(target, [other], latlng(x, 100));
        expect(near(900).kind).toBe("same");
        expect(near(900).items[0].position.x).toBe(900);
        expect(near(100).kind).toBe("point");
    });
});

describe("rows drawn on another image", () => {
    const far = (id) =>
        row(id, {}, { placement: "to_check", page_by: "folio" });
    const near = row("n", {}, { placement: "to_check" });

    it("lists the to-check rows whose position is not on the page's own image, the others never", () => {
        const rows = [far("a"), near, row("c"), far("d")];
        expect(foreignRows(rows).map((r) => r.id)).toEqual(["a", "d"]);
        expect(foreignRows(null)).toEqual([]);
    });

    it("sets them all to « No position » in one gesture", () => {
        const result = noneForeignGesture({ rows: [far("a"), near, far("d")] });
        expect(result.kind).toBe("none_many");
        expect(result.items).toEqual([
            { row: "a", position: { shape: "none" } },
            { row: "d", position: { shape: "none" } },
        ]);
        expect(liveText(result, null, PAGE)).toBe(
            "2 measurements set to no position.",
        );
    });

    it("refuses when no row is drawn on another image", () => {
        expect(noneForeignGesture({ rows: [near] }).refusal).toBe(
            "nothing_foreign",
        );
    });

    it("words the button with the count", () => {
        expect(foreignText(1)).toBe(
            "No position for the 1 measurement drawn on another image",
        );
        expect(foreignText(86)).toBe(
            "No position for the 86 measurements drawn on another image",
        );
    });
});
