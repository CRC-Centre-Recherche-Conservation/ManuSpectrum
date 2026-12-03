import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    droppedText,
    familiesOf,
    instrumentsBody,
    instrumentsOf,
} from "./instruments";

beforeEach(() => {
    mocked.default.translations = {};
});

const row = (family, extra = {}) => ({
    id: Math.random().toString(),
    state: "ready",
    cells: family ? { technique: { value: family, degree: "read" } } : {},
    ...extra,
});

describe("familiesOf", () => {
    it("lists each family once, in the order the dictionary names them", () => {
        expect(
            familiesOf([row("xrf"), row("fors"), row("xrf"), row("raman")]),
        ).toEqual(["fors", "xrf", "raman"]);
    });

    it("skips a row with no technique and a family the page does not know", () => {
        expect(familiesOf([row(null), row("zzz"), row("ftir")])).toEqual([
            "ftir",
        ]);
        expect(familiesOf([])).toEqual([]);
        expect(familiesOf(undefined)).toEqual([]);
    });
});

describe("instrumentsOf and instrumentsBody", () => {
    it("reads the saved instruments of the options", () => {
        expect(instrumentsOf({ instruments: { fors: "i1" } })).toEqual({
            fors: "i1",
        });
        expect(instrumentsOf({})).toEqual({});
        expect(instrumentsOf(null)).toEqual({});
    });

    it("sends only the families present with an instrument", () => {
        expect(
            instrumentsBody(["fors", "xrf"], {
                fors: "i1",
                xrf: "",
                raman: "i3",
            }),
        ).toEqual({ instruments: { fors: "i1" } });
        expect(instrumentsBody(["fors"], {})).toEqual({ instruments: {} });
    });

    it("keeps a saved instrument of a family no row holds now", () => {
        expect(
            instrumentsBody(
                ["fors"],
                { fors: "i1" },
                { xrf: "i2", fors: "old" },
            ),
        ).toEqual({ instruments: { xrf: "i2", fors: "i1" } });
    });
});

describe("droppedText", () => {
    it("says how many instruments the server left out", () => {
        expect(droppedText({ fors: "i1", xrf: "i2" }, { fors: "i1" })).toBe(
            "1 instrument could not be used and was left out.",
        );
        expect(droppedText({ fors: "i1" }, { fors: "i1" })).toBe("");
        expect(droppedText({ fors: "i1", xrf: "i2", raman: "i3" }, {})).toBe(
            "3 instruments could not be used and were left out.",
        );
    });
});
