import { describe, expect, it } from "vitest";

import {
    displayGroups,
    flatOptions,
    foldText,
    menuPosition,
    moveActive,
} from "./displays.js";

const cfg = (configid, name, family, extra = {}) => ({
    configid,
    name,
    family,
    config: { display: {}, ...extra },
});

const CONFIGS = [
    cfg("a", "XRF - energy / counts", "xrf", { presetKey: "xrf" }),
    cfg("b", "XRF - channel / counts", "xrf", { presetKey: "xrf_channel" }),
    cfg("c", "FTIR - Réflexion", "ftir", { presetKey: "ftir_reflection" }),
    cfg("d", "Lab Raman", "raman", { display: { xAxisLabel: "Raman shift" } }),
    cfg("e", "Mine", null),
];

const keys = (groups) => groups.map((g) => g.key);
const ids = (group) => group.options.map((o) => o.configid);

describe("foldText", () => {
    it("drops accents and case", () => {
        expect(foldText("Réflexion ÉNERGIE")).toBe("reflexion energie");
    });

    it("keeps the spaces, writes ß as ss and gives an empty text for null", () => {
        expect(foldText("  Éléphant ")).toBe("  elephant ");
        expect(foldText("Straße")).toBe("strasse");
        expect(foldText(null)).toBe("");
    });
});

describe("displayGroups", () => {
    const base = {
        configs: CONFIGS,
        techniquePreset: "xrf",
        usedIds: [],
        fileFamily: "xrf",
        query: "",
        othersOpen: false,
    };

    it("puts the technique's config in technique only, even when used", () => {
        const groups = displayGroups({ ...base, usedIds: ["a", "d"] });
        expect(keys(groups)).toEqual(["technique", "used", "family", "others"]);
        expect(ids(groups[0])).toEqual(["a"]);
        expect(ids(groups[1])).toEqual(["d"]);
        expect(ids(groups[2])).toEqual(["b"]);
        expect(ids(groups[3])).toEqual(["c", "e"]);
    });

    it("lists used before family", () => {
        const groups = displayGroups({
            ...base,
            techniquePreset: null,
            usedIds: new Set(["c"]),
        });
        expect(keys(groups)).toEqual(["used", "family", "others"]);
    });

    it("folds others and counts them", () => {
        const others = displayGroups(base).find((g) => g.key === "others");
        expect(others.folded).toBe(true);
        expect(others.total).toBe(3);
        expect(
            displayGroups({ ...base, othersOpen: true }).find(
                (g) => g.key === "others",
            ).folded,
        ).toBe(false);
    });

    it("filters on the query and unfolds others", () => {
        const groups = displayGroups({ ...base, query: "REFLÉ" });
        expect(keys(groups)).toEqual(["others"]);
        expect(ids(groups[0])).toEqual(["c"]);
        expect(groups[0].folded).toBe(false);
    });

    it("matches the family and the axis labels", () => {
        expect(ids(displayGroups({ ...base, query: "raman" })[0])).toEqual([
            "d",
        ]);
        expect(ids(displayGroups({ ...base, query: "shift" })[0])).toEqual([
            "d",
        ]);
    });

    it("returns nothing when no config matches", () => {
        expect(displayGroups({ ...base, query: "zzz" })).toEqual([]);
    });

    it("reads a missing family as null", () => {
        const [group] = displayGroups({
            ...base,
            techniquePreset: null,
            fileFamily: null,
            configs: [{ configid: "x", name: "N" }],
        });
        expect(group.options[0].family).toBeNull();
    });
});

describe("flatOptions", () => {
    it("skips folded groups", () => {
        const groups = displayGroups({
            configs: CONFIGS,
            techniquePreset: "xrf",
            usedIds: [],
            fileFamily: "xrf",
            query: "",
            othersOpen: false,
        });
        expect(flatOptions(groups).map((o) => o.configid)).toEqual(["a", "b"]);
    });
});

describe("moveActive", () => {
    it("wraps around", () => {
        expect(moveActive(5, 0, -1)).toBe(4);
        expect(moveActive(5, 4, 1)).toBe(0);
        expect(moveActive(5, 1, 1)).toBe(2);
    });
    it("is -1 on an empty list", () => {
        expect(moveActive(0, 0, 1)).toBe(-1);
    });
});

describe("menuPosition", () => {
    const viewport = { width: 1000, height: 600 };
    it("opens below the anchor", () => {
        expect(
            menuPosition(
                { top: 100, bottom: 130, left: 50 },
                { width: 200, height: 150 },
                viewport,
            ),
        ).toEqual({ top: 130, left: 50 });
    });
    it("flips above when it would cross the bottom margin", () => {
        expect(
            menuPosition(
                { top: 500, bottom: 530, left: 50 },
                { width: 200, height: 150 },
                viewport,
            ),
        ).toEqual({ top: 350, left: 50 });
    });
    it("stays 8 px inside the viewport", () => {
        expect(
            menuPosition(
                { top: 10, bottom: 20, left: -30 },
                { width: 200, height: 590 },
                viewport,
            ),
        ).toEqual({ top: 8, left: 8 });
        expect(
            menuPosition(
                { top: 100, bottom: 130, left: 950 },
                { width: 200, height: 50 },
                viewport,
            ).left,
        ).toBe(792);
    });
});
