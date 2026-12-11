import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    closeupActions,
    closeupLine,
    frameCount,
    rowFilesText,
    thumbnailOf,
} from "./images";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

const REVIEW = { state: "review" };
const image = (extra = {}) => ({
    id: "i1",
    name: "<b>mac.jpg</b>",
    nature: "image",
    closeup: null,
    ...extra,
});

describe("thumbnailOf", () => {
    const urlOf = (id, width) => `/img/${id}?w=${width}`;

    it("asks the preview route for the small size of an image", () => {
        expect(thumbnailOf(image(), urlOf)).toBe("/img/i1?w=256");
    });

    it("gives nothing for a file that is not an image or has no id", () => {
        expect(thumbnailOf(image({ nature: "measure" }), urlOf)).toBe("");
        expect(thumbnailOf(image({ id: null }), urlOf)).toBe("");
        expect(thumbnailOf(null, urlOf)).toBe("");
    });
});

describe("closeupLine", () => {
    it("is null for a file that is no isolated image", () => {
        expect(closeupLine(image())).toBeNull();
    });

    it("names the measurement an attached image is a view of", () => {
        expect(
            closeupLine(
                image({ closeup: { mode: "attach", target: "MA-12" } }),
            ),
        ).toBe("Macro/micro view of the measurement MA-12");
        expect(
            closeupLine(image({ closeup: { mode: "attach", target: null } })),
        ).toBe("Macro/micro view of a measurement");
    });

    it("says an image on its own makes an analysis of its own", () => {
        expect(
            closeupLine(image({ closeup: { mode: "own", target: "MA-12" } })),
        ).toBe("Separate macro/micro analysis");
    });
});

describe("closeupActions", () => {
    it("offers nothing on a photo the card refuses", () => {
        for (const code of ["closeup_format", "closeup_too_large"]) {
            const refused = (mode, target) =>
                image({
                    closeup: { mode, target },
                    decision: "aside",
                    cause: { code, label: "refused" },
                });
            expect(closeupActions(refused("attach", "MA-12"), REVIEW)).toEqual(
                [],
            );
            expect(closeupActions(refused("own", "MA-12"), REVIEW)).toEqual([]);
        }
    });

    const own = (target) => image({ closeup: { mode: "own", target } });
    const attached = image({ closeup: { mode: "attach", target: "MA-12" } });

    it("offers the other mode, in review only", () => {
        expect(closeupActions(attached, REVIEW)).toEqual(["own"]);
        expect(closeupActions(own("MA-12"), REVIEW)).toEqual(["attach"]);
        expect(closeupActions(attached, { state: "written" })).toEqual([]);
        expect(closeupActions(attached, null)).toEqual([]);
    });

    it("does not offer to attach an image whose name codes no measurement", () => {
        expect(closeupActions(own(null), REVIEW)).toEqual([]);
    });

    it("offers nothing for a grouped image or a file without an id", () => {
        expect(closeupActions(image(), REVIEW)).toEqual([]);
        expect(closeupActions({ ...attached, id: null }, REVIEW)).toEqual([]);
    });
});

describe("frameCount", () => {
    const row = (value) => ({ cells: { position: { value } } });

    it("counts the frames of a list-shaped position", () => {
        expect(frameCount(row({ frames: [{ x: 1 }, { x: 2 }] }))).toBe(2);
    });

    it("counts a single position as one frame and none or no position as zero", () => {
        expect(frameCount(row({ shape: "rect", image: "u", x: 1 }))).toBe(1);
        expect(frameCount(row({ shape: "none" }))).toBe(0);
        expect(frameCount(row(null))).toBe(0);
        expect(frameCount({})).toBe(0);
    });
});

describe("rowFilesText", () => {
    const files = (...natures) => natures.map((nature) => ({ nature }));

    it("counts the files of a point row as before", () => {
        expect(rowFilesText({ kind: "point", files: files("measure") })).toBe(
            "1",
        );
        expect(rowFilesText({ files: [] })).toBe("0");
    });

    it("counts the images and the frames of an imaging row", () => {
        const row = {
            kind: "imaging",
            files: files("image", "image", "image"),
            cells: { position: { value: { frames: [{}, {}] } } },
        };
        expect(rowFilesText(row)).toBe("3 images, 2 frames");
        expect(
            rowFilesText({
                kind: "imaging",
                files: files("image"),
                cells: {},
            }),
        ).toBe("1 image");
    });

    it("leaves the other files of an imaging row in the count", () => {
        expect(rowFilesText({ kind: "imaging", files: files("table") })).toBe(
            "1",
        );
    });
});
