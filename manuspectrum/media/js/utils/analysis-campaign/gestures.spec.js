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
    groupLabel,
    liveText,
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

describe("pointGesture", () => {
    const ask = (rows, at, extra = {}) =>
        pointGesture({
            rows,
            row: rows[0],
            page: PAGE,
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

    it("ignores a point still to check, one on another image and the row's own point", () => {
        const toCheck = row(
            "b",
            { position: cell(point(320, 640), "read", "annotations") },
            { placement: "to_check" },
        );
        const elsewhere = placed("c", 320, 640);
        elsewhere.cells.position.value.image = "https://iiif.test/image/2";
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

describe("zoneGesture", () => {
    const ask = (a, b, extra = {}) =>
        zoneGesture({
            row: row("a"),
            page: PAGE,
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
    const away = row("a", { position: cell(there) }, { placement: "placed" });

    it("is never moved by a click, a zone or typed pixels on this page", () => {
        const base = { rows: [away], row: away, page: PAGE, frame: FRAME };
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

    it("moves on its own page, and a position still to check or none is placed anywhere", () => {
        const mine = placed("a", 10, 10);
        expect(
            pointGesture({
                rows: [mine],
                row: mine,
                page: PAGE,
                frame: FRAME,
                latlng: latlng(50, 50),
                zoom: 5,
            }).kind,
        ).toBe("point");
        const toCheck = row(
            "b",
            { position: cell(there, "read", "annotations") },
            { placement: "to_check" },
        );
        expect(
            pointGesture({
                rows: [toCheck],
                row: toCheck,
                page: PAGE,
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
        expect(groupLabel({ page: null, label: "" })).toBe("Without a page");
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
    const imaging = (value, extra = {}) =>
        row("i", value ? { position: cell(value) } : {}, {
            kind: "imaging",
            placement: value ? "placed" : "to_place",
            ...extra,
        });
    const draw = (target, frame = FRAME, page = PAGE) =>
        zoneGesture({
            row: target,
            page,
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
            frame: FRAME,
            text: "10 20 30 40",
        });
        expect(result.kind).toBe("zone");
        expect(result.items[0].position.frames).toHaveLength(2);
    });

    it("keeps a point as a point and refuses it on another page than its frames", () => {
        const held = imaging({ frames: [rect(OTHER)] });
        expect(
            pointGesture({
                rows: [held],
                row: held,
                page: PAGE,
                frame: FRAME,
                latlng: latlng(50, 50),
                zoom: 5,
            }).refusal,
        ).toBe("elsewhere");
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
            frame: FRAME,
            a: latlng(300, 400),
            b: latlng(500, 900),
        });
        expect(result.items[0].position.shape).toBe("rect");
        expect(result.items[0].position.frames).toBeUndefined();
    });

    it("sees the points of the other rows through their frames", () => {
        const other = placed("o", 100, 100);
        const result = pointGesture({
            rows: [other, imaging(null)],
            row: imaging(null),
            page: PAGE,
            frame: FRAME,
            latlng: latlng(102, 100),
            zoom: 5,
        });
        expect(result.kind).toBe("same");
    });
});
