import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "fr", urls: {} },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));

import { imageLine, loadViews, manifestUrl, viewsOf } from "./manifest";

const canvas = (id, label) => ({ id, type: "Canvas", label });

const MANIFEST = {
    "@context": "http://iiif.io/api/presentation/3/context.json",
    type: "Manifest",
    items: [
        canvas("c1", { fr: ["Folio 1 recto"], en: ["Folio 1 recto EN"] }),
        canvas("c2", { en: ["Folio 1 verso"], none: ["f. 1v"] }),
        canvas("c3", { de: ["Blatt 2"], en: ["Leaf 2"] }),
        canvas("c4", { none: ["Ohne Sprache"] }),
        { id: "c5", type: "Canvas" },
        canvas("c6", { fr: [""], en: ["", "Second"] }),
    ],
};

describe("viewsOf", () => {
    it("reads the labels in the page language, else none, else the first value, in order", () => {
        expect(viewsOf(MANIFEST, "fr")).toEqual([
            { label: "Folio 1 recto", canvas: "c1" },
            { label: "f. 1v", canvas: "c2" },
            { label: "Blatt 2", canvas: "c3" },
            { label: "Ohne Sprache", canvas: "c4" },
            { label: "", canvas: "c5" },
            { label: "Second", canvas: "c6" },
        ]);
    });

    it("takes the page language from arches when none is given", () => {
        expect(viewsOf(MANIFEST)[0].label).toBe("Folio 1 recto");
    });

    it("another language picks its own value", () => {
        expect(viewsOf(MANIFEST, "en").map((v) => v.label)[0]).toBe(
            "Folio 1 recto EN",
        );
    });

    it("keeps canvases only", () => {
        const found = viewsOf(
            {
                items: [
                    canvas("c1", { en: ["a"] }),
                    { id: "x", type: "Range" },
                    { type: "Canvas", label: { en: ["no id"] } },
                ],
            },
            "en",
        );
        expect(found).toEqual([{ label: "a", canvas: "c1" }]);
    });

    it("answers an empty list for a manifest without items or not an object", () => {
        expect(viewsOf({}, "en")).toEqual([]);
        expect(viewsOf(null, "en")).toEqual([]);
        expect(viewsOf({ items: "x" }, "en")).toEqual([]);
    });

    it("a label that is not a language map gives an empty label", () => {
        expect(viewsOf({ items: [canvas("c1", "text")] }, "en")).toEqual([
            { label: "", canvas: "c1" },
        ]);
    });
});

describe("imageLine", () => {
    it("counts the views of a document with images", () => {
        expect(imageLine([{}, {}, {}])).toEqual({ key: "views", count: 3 });
    });

    it("names a document without views", () => {
        expect(imageLine([])).toEqual({ key: "none", count: 0 });
    });
});

describe("manifestUrl", () => {
    it("asks the function the page publishes", () => {
        expect(
            manifestUrl("d1", {
                iiif_manifest_v3: (id) => `/iiif/v3/manifest/${id}`,
            }),
        ).toBe("/iiif/v3/manifest/d1");
    });

    it("throws a named error when the page lacks it", () => {
        expect(() => manifestUrl("d1", {})).toThrow(/iiif_manifest_v3/);
    });
});

describe("loadViews", () => {
    const answer = (body, status = 200) =>
        new Response(typeof body === "string" ? body : JSON.stringify(body), {
            status,
        });

    it("reads the manifest and returns its views", async () => {
        const fetchImpl = vi.fn(async () => answer(MANIFEST));
        const views = await loadViews({
            fetchImpl,
            url: "/iiif/v3/manifest/d1",
            language: "en",
        });
        expect(views).toHaveLength(6);
        const [url, init] = fetchImpl.mock.calls[0];
        expect(url).toBe("/iiif/v3/manifest/d1");
        expect(init.method).toBe("GET");
    });

    it("resolves [] on a 404", async () => {
        const fetchImpl = vi.fn(async () => answer("", 404));
        expect(await loadViews({ fetchImpl, url: "/m" })).toEqual([]);
    });

    it("lets any other failure through", async () => {
        const fetchImpl = vi.fn(async () => answer("", 500));
        await expect(loadViews({ fetchImpl, url: "/m" })).rejects.toMatchObject(
            {
                reason: "http_500",
            },
        );
    });

    it("a network failure is thrown, not an empty list", async () => {
        const fetchImpl = vi.fn().mockRejectedValue(new TypeError("down"));
        await expect(loadViews({ fetchImpl, url: "/m" })).rejects.toMatchObject(
            {
                reason: "network",
            },
        );
    });
});
