import { describe, expect, it } from "vitest";

import {
    canvasOfPage,
    counts,
    framesOnPage,
    groupsOf,
    pageOfCanvas,
    nextToPlace,
    pagesOfRow,
    positionCount,
    positionsOf,
    rovingOrder,
    stateOf,
} from "./image-list";

const page = (n, extra = {}) => ({
    canvas: `https://iiif.test/canvas/${n}`,
    label: `f. ${n}r`,
    folio: `${n}r`,
    service: `https://iiif.test/image/${n}`,
    width: 100,
    height: 200,
    placeable: true,
    reason: null,
    ...extra,
});
const PAGES = [page(1), page(2), page(3)];

const canvasOf = (folio) =>
    PAGES.find((p) => p.folio === folio)?.canvas ?? null;
const row = (id, folio, placement, extra = {}) => ({
    id,
    placement,
    page: canvasOf(folio),
    cells: {
        folio: { value: folio },
        code: { value: `code-${id}` },
        position: { value: null },
    },
    ...extra,
});
const placedOn = (n) => ({
    shape: "point",
    image: `https://iiif.test/image/${n}`,
    width: 100,
    height: 200,
    x: 1,
    y: 1,
});

describe("stateOf", () => {
    it.each(["to_place", "placed", "to_check", "none", "stored"])(
        "takes the server's %s",
        (placement) => {
            expect(stateOf({ placement })).toBe(placement);
        },
    );

    it("reads the position cell when the row carries no state", () => {
        const cell = (value, source) => ({
            cells: { position: { value, source } },
        });
        expect(stateOf(cell(null))).toBe("to_place");
        expect(stateOf({ cells: {} })).toBe("to_place");
        expect(stateOf(cell({ shape: "none" }, "typed"))).toBe("none");
        expect(stateOf(cell(placedOn(1), "annotations"))).toBe("to_check");
        expect(stateOf(cell(placedOn(1), "typed"))).toBe("placed");
    });

    it("ignores a state it does not know", () => {
        expect(stateOf({ placement: "weird", cells: {} })).toBe("to_place");
    });

    it("gives to_place for no row", () => {
        expect(stateOf(null)).toBe("to_place");
    });
});

describe("groupsOf", () => {
    it("lays the rows under the page their folio names, in the page order", () => {
        const groups = groupsOf(
            [
                row("c", "3r", "to_place"),
                row("a", "1r", "to_place"),
                row("b", "1r", "placed"),
            ],
            PAGES,
        );
        expect(groups.map((g) => [g.key, g.rows.map((r) => r.id)])).toEqual([
            [PAGES[0].canvas, ["a", "b"]],
            [PAGES[2].canvas, ["c"]],
        ]);
        expect(groups[0].page).toBe(PAGES[0]);
        expect(groups[0].label).toBe("f. 1r");
    });

    it("keeps the order of the rows inside a page", () => {
        const groups = groupsOf(
            [row("z", "2r", "to_place"), row("y", "2r", "to_place")],
            PAGES,
        );
        expect(groups[0].rows.map((r) => r.id)).toEqual(["z", "y"]);
    });

    it("puts the rows without a folio, or on no page, last in one group", () => {
        const groups = groupsOf(
            [
                row("none", null, "to_place"),
                row("lost", "99v", "to_place"),
                row("a", "1r", "to_place"),
                row("blank", "", "to_place"),
            ],
            PAGES,
        );
        expect(groups.map((g) => g.page && g.page.folio)).toEqual(["1r", null]);
        expect(groups[1].key).toBe("without-folio");
        expect(groups[1].rows.map((r) => r.id)).toEqual([
            "none",
            "lost",
            "blank",
        ]);
    });

    it("has no group for a page without a row, nor an empty last group", () => {
        expect(groupsOf([], PAGES)).toEqual([]);
        expect(groupsOf([row("a", "1r", "placed")], PAGES)).toHaveLength(1);
    });

    it("lays a row under the page the server names, whatever its cells say", () => {
        const groups = groupsOf(
            [
                row("a", "1r", "placed", {
                    page: PAGES[2].canvas,
                    cells: {
                        folio: { value: "1r" },
                        position: { value: placedOn(1) },
                    },
                }),
            ],
            PAGES,
        );
        expect(groups[0].page).toBe(PAGES[2]);
    });

    it("lays a row whose page is not in the list with the rows of no page", () => {
        const groups = groupsOf(
            [row("a", "1r", "placed", { page: "https://iiif.test/gone" })],
            PAGES,
        );
        expect(groups.map((g) => g.key)).toEqual(["without-folio"]);
    });

    it("lays every row under the single group when there is no page", () => {
        const groups = groupsOf([row("a", "1r", "to_place")], []);
        expect(groups.map((g) => g.key)).toEqual(["without-folio"]);
        expect(groupsOf(null, null)).toEqual([]);
    });

    it("carries the counts of each group", () => {
        const [group] = groupsOf(
            [row("a", "1r", "to_place"), row("b", "1r", "placed")],
            PAGES,
        );
        expect(group.counts).toEqual(counts(group));
    });
});

describe("the viewer's canvases and the pages", () => {
    const viewer = PAGES.map((p) => ({ id: p.service, label: p.label }));

    it("finds the canvas of every page of the server (D5), and the page of every canvas", () => {
        for (const entry of PAGES) {
            expect(canvasOfPage(PAGES, viewer, entry).id).toBe(entry.service);
            expect(pageOfCanvas(PAGES, viewer, entry.service)).toBe(entry);
        }
    });

    it("compares the services without /info.json or a trailing slash", () => {
        const spelled = viewer.map((c) => ({ ...c, id: `${c.id}/info.json` }));
        expect(canvasOfPage(PAGES, spelled, PAGES[1]).id).toBe(spelled[1].id);
        expect(pageOfCanvas(PAGES, viewer, `${PAGES[1].service}/`)).toBe(
            PAGES[1],
        );
    });

    it("falls back to the position in the manifest when the services are named another way", () => {
        const moved = viewer.map((c, at) => ({
            ...c,
            id: `https://old/${at}`,
        }));
        expect(canvasOfPage(PAGES, moved, PAGES[2])).toBe(moved[2]);
        expect(pageOfCanvas(PAGES, moved, "https://old/1")).toBe(PAGES[1]);
        expect(canvasOfPage(PAGES, moved.slice(1), PAGES[2])).toBeNull();
    });

    it("never matches a page without an image service to a canvas without one", () => {
        const bare = page(4, {
            service: null,
            placeable: false,
            reason: "no_service",
        });
        const pages = [...PAGES, bare];
        const canvases = [...viewer, { id: null, label: "f. 4r" }];
        expect(canvasOfPage(pages, canvases, bare)).toBeNull();
        expect(pageOfCanvas(pages, canvases, null)).toBeNull();
    });
});

describe("counts", () => {
    it("counts each state, the total and the rows still to deal with", () => {
        const group = {
            rows: [
                row("a", "1r", "to_place"),
                row("b", "1r", "to_place"),
                row("c", "1r", "to_check"),
                row("d", "1r", "placed"),
                row("e", "1r", "none"),
                row("f", "1r", "stored"),
            ],
        };
        expect(counts(group)).toEqual({
            total: 6,
            to_place: 2,
            to_check: 1,
            placed: 1,
            none: 1,
            stored: 1,
            open: 3,
        });
    });

    it("is zero for an empty group", () => {
        expect(counts({ rows: [] }).total).toBe(0);
        expect(counts(null).open).toBe(0);
    });
});

describe("rovingOrder and nextToPlace", () => {
    const groups = () =>
        groupsOf(
            [
                row("a", "1r", "placed"),
                row("b", "1r", "to_place"),
                row("c", "2r", "to_place"),
                row("d", "2r", "none"),
                row("e", "3r", "to_place"),
                row("f", null, "to_place"),
            ],
            PAGES,
        );

    it("lists the rows in the order of the screen", () => {
        expect(rovingOrder(groups())).toEqual(["a", "b", "c", "d", "e", "f"]);
        expect(rovingOrder(null)).toEqual([]);
    });

    it("goes to the next row of the page still to place", () => {
        expect(nextToPlace(groups(), "a")).toBe("b");
    });

    it("stays on the page before leaving it", () => {
        const list = groupsOf(
            [
                row("a", "1r", "to_place"),
                row("x", "2r", "to_place"),
                row("b", "1r", "to_place"),
            ],
            PAGES,
        );
        expect(nextToPlace(list, "a")).toBe("b");
    });

    it("moves on to the following pages, then the rows without a folio", () => {
        expect(nextToPlace(groups(), "b")).toBe("c");
        expect(nextToPlace(groups(), "c")).toBe("e");
        expect(nextToPlace(groups(), "e")).toBe("f");
    });

    it("wraps to the start, and is null when nothing is left", () => {
        expect(nextToPlace(groups(), "f")).toBe("b");
        const done = groupsOf([row("a", "1r", "placed")], PAGES);
        expect(nextToPlace(done, "a")).toBeNull();
        expect(nextToPlace([], null)).toBeNull();
    });

    it("starts from the top without a current row, or one that is gone", () => {
        expect(nextToPlace(groups(), null)).toBe("b");
        expect(nextToPlace(groups(), "gone")).toBe("b");
    });

    it("never answers the current row", () => {
        const only = groupsOf([row("a", "1r", "to_place")], PAGES);
        expect(nextToPlace(only, "a")).toBeNull();
    });

    it("does not count a row to check as still to place", () => {
        const list = groupsOf(
            [row("a", "1r", "to_check"), row("b", "1r", "to_place")],
            PAGES,
        );
        expect(nextToPlace(list, null)).toBe("b");
    });
});

describe("a row with frames on several pages", () => {
    const frame = (n) => ({ ...placedOn(n), shape: "rect", w: 5, h: 5 });
    const imaging = row("img", "", "placed", {
        kind: "imaging",
        page: PAGES[0].canvas,
        frame_pages: [PAGES[0].canvas, PAGES[2].canvas],
        cells: {
            code: { value: "code-img" },
            position: { value: { frames: [frame(1), frame(3)] } },
        },
    });

    it("is placed", () => {
        expect(stateOf(imaging)).toBe("placed");
        expect(
            stateOf({ cells: { position: { value: { frames: [frame(1)] } } } }),
        ).toBe("placed");
        expect(
            stateOf({ cells: { position: { value: { frames: [] } } } }),
        ).toBe("to_place");
    });

    it("sits under each page it has a frame on", () => {
        const groups = groupsOf([imaging, row("p", "2r", "to_place")], PAGES);
        expect(groups.map((g) => [g.key, g.rows.map((r) => r.id)])).toEqual([
            [PAGES[0].canvas, ["img"]],
            [PAGES[1].canvas, ["p"]],
            [PAGES[2].canvas, ["img"]],
        ]);
    });

    it("sits under the page the server says when it sends no page per frame", () => {
        const groups = groupsOf([{ ...imaging, frame_pages: [] }], PAGES);
        expect(groups.map((g) => g.key)).toEqual([PAGES[0].canvas]);
    });

    it("is reached once by the keyboard", () => {
        expect(rovingOrder(groupsOf([imaging], PAGES))).toEqual(["img"]);
    });
});

describe("pagesOfRow and framesOnPage", () => {
    const rect = (n) => ({ ...placedOn(n), shape: "rect", w: 5, h: 5 });
    const imaging = {
        id: "img",
        page: PAGES[0].canvas,
        frame_pages: [PAGES[0].canvas, null, PAGES[2].canvas],
        cells: {
            position: { value: { frames: [rect(1), rect(9), rect(3)] } },
        },
    };

    it("names the distinct pages of the frames, else the page of the row", () => {
        expect(pagesOfRow(imaging)).toEqual([PAGES[0].canvas, PAGES[2].canvas]);
        expect(pagesOfRow({ page: "c", frame_pages: [] })).toEqual(["c"]);
        expect(pagesOfRow({ frame_pages: [null] })).toEqual([]);
        expect(pagesOfRow(null)).toEqual([]);
    });

    it("gives the frames the server lays on a page, one that sits on none going to the row's page", () => {
        expect(framesOnPage(imaging, PAGES[0].canvas)).toEqual([
            rect(1),
            rect(9),
        ]);
        expect(framesOnPage(imaging, PAGES[2].canvas)).toEqual([rect(3)]);
        expect(framesOnPage(imaging, PAGES[1].canvas)).toEqual([]);
    });

    it("gives a single position on the page of its row", () => {
        const single = {
            page: PAGES[1].canvas,
            cells: { position: { value: placedOn(2) } },
        };
        expect(framesOnPage(single, PAGES[1].canvas)).toEqual([placedOn(2)]);
        expect(framesOnPage(single, PAGES[0].canvas)).toEqual([]);
    });
});

describe("positionsOf", () => {
    const pt = (x) => ({ shape: "point", image: "i", x, y: 1 });
    const held = (frames, extra = {}) => ({
        ...row("m", "12r", "placed", extra),
        cells: { position: { value: { frames } } },
    });

    it("lists the positions in order with the canvas the server lays each on", () => {
        const list = positionsOf(
            held([pt(1), pt(2)], { frame_pages: ["c-a", null], page: "c-row" }),
        );
        expect(
            list.map((one) => [one.index, one.position.x, one.canvas]),
        ).toEqual([
            [0, 1, "c-a"],
            [1, 2, "c-row"],
        ]);
    });

    it("counts a lone position as one, none and the decision none as zero", () => {
        expect(positionCount(held([pt(1), pt(2), pt(3)]))).toBe(3);
        expect(positionCount({ cells: { position: { value: pt(1) } } })).toBe(
            1,
        );
        expect(
            positionCount({
                cells: { position: { value: { shape: "none" } } },
            }),
        ).toBe(0);
        expect(positionCount(row("x", "12r", "to_place"))).toBe(0);
    });

    it("keeps several positions of one row on the same page", () => {
        const list = framesOnPage(
            held([pt(1), pt(2)], { frame_pages: ["c-a", "c-a"] }),
            "c-a",
        );
        expect(list.map((one) => one.x)).toEqual([1, 2]);
    });
});
