import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({ default: { translations: {} } }));

import {
    descriptionOf,
    factsView,
    firstLanguage,
    plotOf,
    previewConfig,
    previewNote,
    warningText,
} from "./preview-view";
import { resetReference, setFields } from "./reference";

const CSV = "wavelength (nm),reflectance\n400,0.1\n410,0.2\n420,0.3\n";
const STORED = {
    presetKey: "fors",
    display: {
        xAxisLabel: "Wavelength (nm)",
        yAxisLabel: "Reflectance",
        xReversed: true,
    },
};
const TEXT = { xAxis: "X Axis", xAxisPoint: "Point", yAxis: "Y Axis" };

describe("previewConfig", () => {
    const configs = [{ configid: "c1", config: { listed: true } }];

    it("prefers the renderer list, then the answer", () => {
        expect(
            previewConfig(
                { display: { config_id: "c1", config: { own: true } } },
                configs,
            ),
        ).toEqual({ listed: true });
        expect(
            previewConfig(
                { display: { config_id: "c2", config: { own: true } } },
                configs,
            ),
        ).toEqual({ own: true });
    });

    it("is null without a display", () => {
        expect(
            previewConfig({ display: { config_id: null } }, configs),
        ).toBeNull();
        expect(previewConfig({}, configs)).toBeNull();
    });
});

describe("plotOf", () => {
    it("draws the series under the stored display", () => {
        const plot = plotOf({ csv: CSV, config: STORED, text: TEXT });
        expect(plot.state).toBe("ok");
        expect(plot.traces).toHaveLength(1);
        expect(plot.traces[0]).toMatchObject({
            type: "scatter",
            mode: "lines",
        });
        expect(plot.traces[0].x).toEqual([400, 410, 420]);
        expect(plot.xLabel).toBe("Wavelength (nm)");
        expect(plot.yLabel).toBe("Reflectance");
        expect(plot.xReversed).toBe(true);
        expect(plot.noDisplay).toBe(false);
    });

    it("draws without a display under the generic titles", () => {
        const plot = plotOf({ csv: CSV, config: null, text: TEXT });
        expect(plot.state).toBe("ok");
        expect(plot.noDisplay).toBe(true);
        expect(plot.xLabel).toBe("X Axis");
        expect(plot.yLabel).toBe("Y Axis");
    });

    it("says when there is no CSV or it cannot be drawn", () => {
        expect(plotOf({ csv: null, config: STORED, text: TEXT }).state).toBe(
            "no_csv",
        );
        expect(
            plotOf({ csv: "a,b\nx,y\n", config: STORED, text: TEXT }).state,
        ).toBe("invalid");
    });
});

describe("warningText", () => {
    it("words a known code and keeps an unknown one", () => {
        expect(warningText("no_calibration")).toMatch(/energy calibration/);
        expect(warningText("calibration_unit_unknown")).toMatch(/in keV/);
        expect(warningText("calibration_unit_assumed")).toMatch(/as keV/);
        expect(warningText("odd_thing")).toBe("odd_thing");
    });
});

describe("factsView", () => {
    it("labels each fact and joins its unit", () => {
        expect(
            factsView([
                { key: "tube_voltage", value: "40", unit: "kV" },
                { key: "detector", value: "SDD", unit: null },
            ]),
        ).toEqual([
            { label: "Tube voltage", text: "40 kV" },
            { label: "Detector", text: "SDD" },
        ]);
        expect(factsView(null)).toEqual([]);
    });
});

describe("descriptions in the languages of the site", () => {
    it("reads a language the site has beyond English and French", () => {
        resetReference();
        setFields({ languages: ["en", "fr", "de"] });
        const description = { de: "Deutsch", fr: "Français" };
        expect(descriptionOf(description, "de")).toBe("Deutsch");
        expect(firstLanguage(description, "de-AT")).toBe("de");
        expect(firstLanguage({ fr: "Français" }, "de")).toBe("fr");
        resetReference();
    });
});

describe("descriptionOf and firstLanguage", () => {
    const description = { en: "English", fr: "" };

    it("falls back to the other language", () => {
        expect(descriptionOf(description, "en")).toBe("English");
        expect(descriptionOf(description, "fr")).toBe("English");
        expect(descriptionOf(null, "fr")).toBe("");
    });

    it("opens the tab of the page's language when it has text", () => {
        expect(firstLanguage({ en: "a", fr: "b" }, "fr")).toBe("fr");
        expect(firstLanguage({ en: "a", fr: "b" }, "en-GB")).toBe("en");
        expect(firstLanguage(description, "fr")).toBe("en");
        expect(firstLanguage(null, "fr")).toBe("fr");
    });
});

describe("previewNote", () => {
    it("explains an empty or unreadable preview", () => {
        expect(previewNote({ plot: { state: "no_csv" } })).toMatch(/No CSV/);
        expect(previewNote({ plot: { state: "invalid" } })).toMatch(
            /cannot be drawn/,
        );
    });

    it("explains a curve drawn without display", () => {
        expect(previewNote({ plot: { state: "ok", noDisplay: true } })).toMatch(
            /No display/,
        );
    });

    it("warns of a display the file contradicts while it is undecided", () => {
        const plot = { state: "ok", noDisplay: false };
        const pending = { cause: "content_vs_display", decision: "pending" };
        expect(previewNote({ plot, row: pending })).toMatch(/another quantity/);
        expect(
            previewNote({ plot, row: { ...pending, decision: "ready" } }),
        ).toBe("");
        expect(previewNote({ plot, row: null })).toBe("");
    });
});
