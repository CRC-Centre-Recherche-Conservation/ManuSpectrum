import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({ default: { translations: {} } }));

import {
    MENU_SIZE,
    applyParams,
    createListWatch,
    displayCell,
    displayTargets,
    groupHeading,
    menuHeading,
    menuInputs,
    savedConfigId,
    menuLines,
    startIndex,
} from "./display-step";

const csv = (display, extra = {}) => ({
    outcome: "csv",
    technique: { preset: "fors", label: "FORS" },
    display,
    ...extra,
});

describe("displayCell", () => {
    it("says « raw only » for a file with no CSV", () => {
        const cell = displayCell({ outcome: "raw_only", display: {} });
        expect(cell).toMatchObject({
            kind: "raw_only",
            text: "raw only",
            choosable: false,
        });
    });

    it("shows a dash for a file that is neither", () => {
        expect(displayCell({ outcome: "unreadable" })).toMatchObject({
            kind: "na",
            choosable: false,
        });
    });

    it("warns when a CSV has no display", () => {
        const cell = displayCell(csv({ config_id: null, source: "none" }));
        expect(cell).toMatchObject({
            kind: "none",
            text: "no display",
            choosable: true,
        });
    });

    it("tags the technique's display « auto »", () => {
        const cell = displayCell(
            csv({
                config_id: "c1",
                name: "FORS",
                source: "technique",
                auto: true,
            }),
        );
        expect(cell).toMatchObject({
            kind: "auto",
            text: "FORS",
            badge: "automatic",
        });
    });

    it("gives the converter's reason", () => {
        const cell = displayCell(
            csv({ config_id: "c2", name: "XRF channel", source: "converter" }),
        );
        expect(cell).toMatchObject({
            kind: "reason",
            text: "XRF channel",
            badge: "no calibration",
        });
    });

    it("shows a chosen display plainly", () => {
        const cell = displayCell(
            csv({ config_id: "c3", name: "Mine", source: "chosen" }),
        );
        expect(cell).toMatchObject({ kind: "chosen", text: "Mine", badge: "" });
    });
});

describe("menuInputs", () => {
    const configs = [
        { configid: "c1", family: "fors", config: { presetKey: "fors" } },
        { configid: "c2", family: "fors", config: { presetKey: "fors_other" } },
        { configid: "c3", family: "xrf", config: { presetKey: "xrf" } },
    ];
    const rows = [
        csv({ config_id: "c1", source: "technique" }),
        csv({ config_id: "c9", source: "chosen" }),
        csv({ config_id: "c8", source: "converter" }),
        { outcome: "raw_only", display: { config_id: "c7", source: "chosen" } },
    ];

    it("names the technique, family, and the displays chosen in the batch", () => {
        const found = menuInputs({ configs, rows: [rows[0]], tableRows: rows });
        expect(found.techniquePreset).toBe("fors");
        expect(found.fileFamily).toBe("fors");
        expect(found.usedIds).toEqual(["c9", "c8"]);
        expect(found.currentId).toBe("c1");
        expect(found.techniqueCurrent).toBe(true);
    });

    it("has no technique or family when the targets differ", () => {
        const mixed = [rows[0], csv({}, { technique: { preset: "xrf" } })];
        const found = menuInputs({ configs, rows: mixed, tableRows: rows });
        expect(found.techniquePreset).toBeNull();
        expect(found.fileFamily).toBeNull();
        expect(found.currentId).toBeNull();
        expect(found.techniqueCurrent).toBe(false);
    });

    it("has no current display for a target without one", () => {
        const found = menuInputs({
            configs,
            rows: [
                csv({ config_id: null, source: "none" }, { technique: null }),
            ],
            tableRows: [],
        });
        expect(found.techniquePreset).toBeNull();
        expect(found.currentId).toBeNull();
    });
});

describe("displayTargets", () => {
    it("keeps the rows that write a CSV", () => {
        const kept = displayTargets([
            { outcome: "csv", id: 1 },
            { outcome: "raw_only", id: 2 },
        ]);
        expect(kept.map((r) => r.id)).toEqual([1]);
    });
});

describe("groupHeading and menuHeading", () => {
    it("titles the four groups", () => {
        expect(groupHeading({ key: "technique" })).toBe(
            "Default display of the technique",
        );
        expect(groupHeading({ key: "used" })).toBe("Used in this import");
        expect(groupHeading({ key: "family" }, "xrf")).toMatch(
            /^Same family \(.+\)$/,
        );
        expect(groupHeading({ key: "others", total: 7 })).toBe(
            "Other displays (7)",
        );
    });

    it("counts the files in the menu heading", () => {
        expect(menuHeading(1)).toBe("Display of this file");
        expect(menuHeading(3)).toBe("Display of 3 files");
    });
});

describe("applyParams", () => {
    it("asks for the technique's display or a configuration", () => {
        expect(applyParams("technique")).toEqual({ technique: true });
        expect(applyParams("c1")).toEqual({ config_id: "c1" });
    });
});

describe("savedConfigId", () => {
    it("reads the saved configuration, and nothing after a delete", () => {
        expect(savedConfigId({ configid: "n1" })).toBe("n1");
        expect(savedConfigId(undefined)).toBeNull();
        expect(savedConfigId({})).toBeNull();
    });
});

describe("createListWatch", () => {
    it("ignores the list shown at construction and closes when the form is left", () => {
        const watch = createListWatch();
        expect(watch(true)).toBe(false);
        expect(watch(false)).toBe(false);
        expect(watch(true)).toBe(true);
    });
});

describe("MENU_SIZE", () => {
    it("is the box the menu is laid out in", () => {
        expect(MENU_SIZE).toEqual({ width: 300, height: 360 });
    });
});

describe("menuLines", () => {
    const groups = [
        {
            key: "technique",
            folded: false,
            options: [{ name: "FORS", configid: "c1" }],
        },
        {
            key: "others",
            folded: false,
            options: [
                { name: "A", configid: "c2" },
                { name: "B", configid: "c3" },
            ],
        },
        { key: "used", folded: true, options: [{ name: "Z", configid: "c9" }] },
    ];
    const lines = (inputs, query = "") =>
        menuLines(
            groups,
            { fileFamily: null, ...inputs },
            { query, idPrefix: "o-" },
        );

    it("numbers the options of the unfolded groups and leaves the folded one empty", () => {
        const out = lines({ currentId: null, techniqueCurrent: false });
        expect(out.flatMap((l) => l.options.map((o) => o.id))).toEqual([
            "o-0",
            "o-1",
            "o-2",
        ]);
        expect(out[2].options).toEqual([]);
        expect(out[0].options[0].auto).toBe(true);
        expect(out[1].options[0].auto).toBe(false);
    });

    it("marks the technique option current when the target follows its technique", () => {
        const out = lines({ currentId: null, techniqueCurrent: true });
        expect(out[0].options[0].current).toBe(true);
        expect(out[1].options.some((o) => o.current)).toBe(false);
    });

    it("marks the option of the target's own display", () => {
        const out = lines({ currentId: "c3", techniqueCurrent: false });
        expect(out[0].options[0].current).toBe(false);
        expect(out[1].options.map((o) => o.current)).toEqual([false, true]);
    });

    it("folds the others group only without a search", () => {
        const base = { currentId: null, techniqueCurrent: false };
        expect(lines(base)[1].foldable).toBe(true);
        expect(lines(base, " fors ")[1].foldable).toBe(false);
        expect(lines(base)[0].foldable).toBe(false);
    });
});

describe("startIndex", () => {
    it("opens on the current option, else on the first", () => {
        const line = (flags) => ({
            options: flags.map((current) => ({ current })),
        });
        expect(startIndex([line([false, false]), line([false, true])])).toBe(3);
        expect(startIndex([line([false, false])])).toBe(0);
        expect(startIndex([])).toBe(0);
    });
});
