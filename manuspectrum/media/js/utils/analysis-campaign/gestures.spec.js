import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import {
    arrowTarget,
    clearGesture,
    coordinateGesture,
    countsText,
    dropGone,
    findLayer,
    foreignRows,
    foreignText,
    groupLabel,
    keepGesture,
    liveText,
    manyText,
    modeText,
    noneForeignGesture,
    noneGesture,
    placeable,
    pointGesture,
    positionLines,
    pushUndo,
    readOnlyZone,
    refusalText,
    removeGesture,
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

describe("a row holding two positions asked in mode single", () => {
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
    const held = row(
        "i",
        { position: cell({ frames: [frame(5), frame(500)] }) },
        { kind: "imaging", placement: "placed" },
    );

    it("takes a point and a typed point as added positions, never replacing the others", () => {
        const click = pointGesture({
            rows: [held],
            row: held,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: latlng(320, 640),
            zoom: 5,
        });
        expect(click.action).toBe("add");
        expect(click.items[0].position.frames).toHaveLength(3);
        expect(click.items[0].position.frames[2].shape).toBe("point");
        const typed = coordinateGesture({
            row: held,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            text: "320 640",
        });
        expect(typed.items[0].position.frames).toHaveLength(3);
        expect(typed.items[0].position.frames[2].shape).toBe("point");
        expect(refusalText("frames_held")).toBe("");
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

    it("maps P, Z, N, V and M, in either case", () => {
        expect(shortcutOf(event("m"))).toBe("mode");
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
        expect(line).toMatchObject({
            id: "a",
            code: "code-a",
            hint: "Red, Blue · seen under the ink",
            state: "to_check",
            stateText: "To check",
            placeable: true,
            many: "",
            tools: false,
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
    const draw = (target, frame = FRAME, page = PAGE, mode = "single") =>
        zoneGesture({
            mode,
            row: target,
            page,
            pages: PAGES,
            frame,
            a: latlng(300, 400),
            b: latlng(500, 900),
        });

    it("sends its zone as the plain rectangle, with the folio of the page", () => {
        const result = draw(imaging(null));
        expect(result.items[0].position).toMatchObject({
            image: FRAME.image,
            shape: "rect",
            x: 300,
        });
        expect(result.items[0].position.frames).toBeUndefined();
        expect(result.items[0].folio).toBe("31v");
    });

    it("adds to the positions it holds in mode single, which it treats as multiple", () => {
        const held = { frames: [rect(FRAME.image), rect(OTHER)] };
        const result = draw(imaging(held, { page: PAGE.canvas }));
        expect(result.action).toBe("add");
        expect(result.items[0].position.frames).toHaveLength(3);
        expect(result.items[0].position.frames[2].x).toBe(300);
    });

    const click = (target, others = [], at = latlng(50, 50), extra = {}) =>
        pointGesture({
            rows: [target, ...others],
            row: target,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
            ...extra,
        });

    it("refuses a point on another page than its position in mode single, and takes it in mode multiple", () => {
        const held = imaging({ frames: [rect(OTHER)] });
        expect(click(held).refusal).toBe("elsewhere");
        const added = click(held, [], latlng(50, 50), { mode: "multiple" });
        expect(added.action).toBe("add");
        expect(added.items[0].position.frames.map((f) => f.shape)).toEqual([
            "rect",
            "point",
        ]);
    });

    it("undoes by putting the typed value back", () => {
        const held = imaging({ frames: [rect(FRAME.image), rect(OTHER)] });
        const result = draw(held, FRAME, PAGE, "multiple");
        const entry = snapshot([held], result.items, "x");
        expect(entry.items[0].position).toEqual({
            frames: [rect(FRAME.image), rect(OTHER)],
        });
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

describe("mode multiple", () => {
    const two = () =>
        row(
            "m",
            { position: cell({ frames: [point(100, 100), point(900, 900)] }) },
            {
                placement: "placed",
                frame_pages: [PAGE.canvas, OTHER_PAGE.canvas],
            },
        );
    const click = (target, at, extra = {}) =>
        pointGesture({
            rows: [target, ...(extra.others || [])],
            row: target,
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            latlng: at,
            zoom: 5,
            mode: "multiple",
            ...extra,
        });

    it("adds a position last, on any page, and does not ask the list to advance", () => {
        const result = click(two(), latlng(2000, 2000));
        expect(result).toMatchObject({
            kind: "point",
            action: "add",
            index: 2,
            count: 3,
        });
        expect(result.items[0].position.frames).toHaveLength(3);
        expect(result.items[0].position.frames[2].x).toBeCloseTo(2000);
    });

    it("sends the lone position of a row without any as a plain point", () => {
        const result = click(row("a"), latlng(50, 50));
        expect(result.items[0].position.shape).toBe("point");
        expect(result.count).toBe(1);
    });

    it("selects the row's own point within the tolerance instead of adding", () => {
        const result = click(two(), latlng(104, 100));
        expect(result).toEqual({ kind: "select", index: 0, items: [] });
    });

    it("selects only a point of the page shown", () => {
        const result = click(two(), latlng(900, 900));
        expect(result.action).toBe("add");
    });

    it("never declares the same measurement point: a click on another row's point adds a plain point", () => {
        const other = placed("o", 500, 500);
        const result = click(row("a"), latlng(502, 500), { others: [other] });
        expect(result.kind).toBe("point");
        expect(result.items).toHaveLength(1);
    });

    it("moves position k, on any page, replacing it in place", () => {
        const result = click(two(), latlng(104, 100), { moving: 1 });
        expect(result).toMatchObject({ action: "move", index: 1, count: 2 });
        const frames = result.items[0].position.frames;
        expect(frames[0].x).toBe(100);
        expect(frames[1].x).toBeCloseTo(104);
    });

    it("refuses an add while the export's position is still to check, not a move", () => {
        const waiting = row(
            "w",
            { position: cell(point(100, 100), "existing", "annotations") },
            { placement: "to_check" },
        );
        expect(click(waiting, latlng(700, 700)).refusal).toBe("check_first");
        expect(refusalText("check_first")).toMatch(/still to check/);
        expect(click(waiting, latlng(700, 700), { moving: 0 }).action).toBe(
            "move",
        );
    });

    it("adds a zone and typed pixels the same way", () => {
        const zone = zoneGesture({
            row: two(),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            a: latlng(300, 400),
            b: latlng(500, 900),
            mode: "multiple",
        });
        expect(zone).toMatchObject({ kind: "zone", action: "add", count: 3 });
        const typed = coordinateGesture({
            row: two(),
            page: PAGE,
            pages: PAGES,
            frame: FRAME,
            text: "10 20",
            mode: "multiple",
        });
        expect(typed).toMatchObject({ kind: "point", action: "add", index: 2 });
    });

    it("lets any row kind hold several positions", () => {
        const sample = row("p", {}, { kind: "point" });
        const result = click(sample, latlng(50, 50));
        expect(result.action).toBe("add");
    });
});

describe("removeGesture and keepGesture", () => {
    const three = row(
        "m",
        {
            position: cell({
                frames: [point(1, 1), point(2, 2), point(3, 3)],
            }),
        },
        { placement: "placed" },
    );

    it("removes one position and sends the rest", () => {
        const result = removeGesture({ row: three, index: 1 });
        expect(result).toMatchObject({ kind: "remove", index: 1, count: 2 });
        expect(result.items[0].position.frames.map((f) => f.x)).toEqual([1, 3]);
    });

    it("sends the last one left plain and null when none is left", () => {
        const one = row("o", {
            position: cell({ frames: [point(1, 1), point(2, 2)] }),
        });
        expect(removeGesture({ row: one, index: 0 }).items[0].position.x).toBe(
            2,
        );
        const lone = placed("l", 5, 5);
        expect(
            removeGesture({ row: lone, index: 0 }).items[0].position,
        ).toBeNull();
    });

    it("refuses an unknown position and a row that cannot be placed", () => {
        expect(removeGesture({ row: three, index: 3 }).refusal).toBe("no_row");
        expect(removeGesture({ row: null, index: 0 }).refusal).toBe("no_row");
        const stored = row("s", {}, { placement: "stored" });
        expect(removeGesture({ row: stored, index: 0 }).refusal).toBe(
            "not_placeable",
        );
    });

    it("keeps one position only, as the plain item", () => {
        const result = keepGesture({ row: three, index: 2 });
        expect(result).toMatchObject({ kind: "keep", count: 1 });
        expect(result.items[0].position).toEqual(point(3, 3));
        expect(keepGesture({ row: three, index: 7 }).refusal).toBe("no_row");
    });

    it("undoes by putting the typed value back", () => {
        const result = removeGesture({ row: three, index: 0 });
        const entry = snapshot([three], result.items, "x");
        expect(entry.items[0].position.frames).toHaveLength(3);
    });
});

describe("texts of the positions", () => {
    const held = row(
        "m",
        {
            position: cell({
                frames: [
                    point(1, 1),
                    { ...point(2, 2), shape: "rect", w: 5, h: 5 },
                ],
            }),
        },
        { placement: "placed", frame_pages: [PAGE.canvas, OTHER_PAGE.canvas] },
    );

    it("lists the positions with their shape and page, and names the buttons in full", () => {
        const lines = positionLines(held, PAGES);
        expect(lines.map((line) => line.text)).toEqual([
            "1 · point · f. 31v",
            "2 · zone · f. 32r",
        ]);
        expect(lines[1].moveLabel).toBe("Move position 2 (zone, f. 32r)");
        expect(lines[0].removeLabel).toBe("Remove position 1 (point, f. 31v)");
    });

    it("says the mode, the next number and the move", () => {
        expect(modeText("single")).toBe(
            "A click places or moves the position.",
        );
        expect(modeText("multiple", { count: 2 })).toBe(
            "Multiple positions: a click adds position 3.",
        );
        expect(modeText("multiple", { count: 2, moving: 0 })).toBe(
            "Moving position 1: click the new place (Esc to cancel).",
        );
    });

    it("counts a row's positions in the list from two", () => {
        expect(manyText(held)).toBe("Placed · 2 positions");
        expect(manyText(placed("a", 1, 1))).toBe("");
        expect(rowLine(held).many).toBe("Placed · 2 positions");
    });

    it("announces each gesture", () => {
        const at = { label: "f. 31v" };
        const text = (result) => liveText(result, held, at);
        expect(text({ kind: "point", action: "add", index: 1, count: 2 })).toBe(
            "code-m: position 2 added on f. 31v (2 positions).",
        );
        expect(text({ kind: "point", action: "move", index: 0 })).toBe(
            "code-m: position 1 moved to f. 31v.",
        );
        expect(text({ kind: "remove", index: 0, count: 1 })).toMatch(
            /position 1 removed, 1 left/,
        );
        expect(text({ kind: "select", index: 1 })).toBe(
            "Position 2 of code-m selected.",
        );
        expect(text({ kind: "keep", index: 0 })).toMatch(/position 1 kept/);
    });
});

describe("the review's fixes", () => {
    const event = (key, target) => ({
        key,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        target,
    });

    it("lets M act on a focused radio or checkbox, not on a text field", () => {
        expect(
            shortcutOf(event("m", { tagName: "INPUT", type: "radio" })),
        ).toBe("mode");
        expect(
            shortcutOf(event("m", { tagName: "INPUT", type: "checkbox" })),
        ).toBe("mode");
        expect(
            shortcutOf(event("m", { tagName: "INPUT", type: "text" })),
        ).toBeNull();
        expect(shortcutOf(event("m", { tagName: "INPUT" }))).toBeNull();
    });

    describe("the same measurement point of a row holding two points on the page", () => {
        const target = () =>
            row(
                "t",
                {
                    point: cell("P1"),
                    position: cell({
                        frames: [point(100, 100), point(900, 900)],
                    }),
                },
                {
                    placement: "placed",
                    frame_pages: [PAGE.canvas, PAGE.canvas],
                },
            );
        const click = (at) => {
            const other = target();
            return pointGesture({
                rows: [row("a"), other],
                row: row("a"),
                page: PAGE,
                pages: PAGES,
                frame: FRAME,
                latlng: at,
                zoom: 5,
            });
        };

        it("copies the position that was clicked, not the first", () => {
            const result = click(latlng(902, 900));
            expect(result.kind).toBe("same");
            expect(result.items[0].position.x).toBe(900);
            expect(click(latlng(101, 100)).items[0].position.x).toBe(100);
        });
    });

    describe("removing the last position of a row that came from an export", () => {
        const exported = row(
            "x",
            { position: cell(point(1, 1), "existing", "annotations") },
            { placement: "to_check" },
        );

        it("sends null and says the export positions come back to check", () => {
            const result = removeGesture({ row: exported, index: 0 });
            expect(result.items[0].position).toBeNull();
            expect(liveText(result, exported, { label: "f. 31v" })).toBe(
                "code-x: position 1 removed; the positions of the export come back to check.",
            );
        });

        it("keeps the usual sentence for a typed position", () => {
            const lone = placed("l", 5, 5);
            const result = removeGesture({ row: lone, index: 0 });
            expect(liveText(result, lone, { label: "f. 31v" })).toMatch(
                /position 1 removed, 0 left/,
            );
        });
    });
});

describe("the edit and delete buttons of a row", () => {
    it("are offered for a row that holds a position and can be placed", () => {
        const one = rowLine(placed("a", 1, 1));
        expect(one.tools).toBe(true);
        expect(one.editLabel).toBe("Edit the position of code-a");
        expect(one.deleteLabel).toBe("Delete the position of code-a");
        const many = rowLine(
            row(
                "m",
                { position: cell({ frames: [point(1, 1), point(2, 2)] }) },
                { placement: "placed" },
            ),
        );
        expect(many.tools).toBe(true);
        expect(many.deleteLabel).toBe("Delete the positions of code-m");
    });

    it("are not offered without a position, nor on a written or stored row", () => {
        expect(rowLine(row("a")).tools).toBe(false);
        expect(
            rowLine(
                row(
                    "n",
                    { position: cell({ shape: "none" }) },
                    { placement: "none" },
                ),
            ).tools,
        ).toBe(false);
        expect(rowLine({ ...placed("w", 1, 1), state: "written" }).tools).toBe(
            false,
        );
        expect(
            rowLine({ ...placed("s", 1, 1), placement: "stored" }).tools,
        ).toBe(false);
    });
});

describe("clearGesture", () => {
    const pt = (x) => ({
        image: FRAME.image,
        width: FRAME.width,
        height: FRAME.height,
        shape: "point",
        x,
        y: 5,
    });
    const held = row(
        "m",
        { position: cell({ frames: [pt(1), pt(2), pt(3)] }) },
        { placement: "placed" },
    );

    it("takes every position away with null and says how many", () => {
        const result = clearGesture({ row: held });
        expect(result.items).toEqual([{ row: "m", position: null }]);
        expect(result.count).toBe(0);
        expect(liveText(result, held, PAGE)).toBe(
            "code-m: 3 positions removed.",
        );
    });

    it("refuses a row without a position", () => {
        expect(clearGesture({ row: row("z", {}) }).refusal).toBe("no_row");
    });

    it("offers no trash on a row whose position comes from the export", () => {
        const exported = row(
            "x",
            { position: cell(pt(1), "read", "annotations") },
            { placement: "to_check" },
        );
        expect(rowLine(exported).canDelete).toBe(false);
        expect(rowLine(held).canDelete).toBe(true);
    });
});
