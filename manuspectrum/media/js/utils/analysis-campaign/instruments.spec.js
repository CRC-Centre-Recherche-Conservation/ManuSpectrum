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
import {
    resetReference,
    setFields,
    setTechniques,
} from "../measurement-files/reference";

beforeEach(() => {
    mocked.default.translations = {};
    resetReference();
    setFields({
        families: {
            fors: { en: "FORS" },
            xrf: { en: "XRF" },
            ftir: { en: "FTIR" },
            raman: { en: "Raman" },
        },
    });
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

    it("keeps the macro/micro family of a macro or micro item, with its word", () => {
        setFields({
            families: {
                xrf: { en: "XRF" },
                macro_micro: { en: "Macro and micro photography" },
            },
        });
        setTechniques({
            items: [
                { id: "i1", labels: { en: "Macro" }, family: "macro_micro" },
                { id: "i2", labels: { en: "B" }, family: "xrf" },
            ],
        });
        expect(familiesOf([row("i1"), row("i2")])).toEqual([
            "xrf",
            "macro_micro",
        ]);
    });

    it("takes the family of a technique list item", () => {
        setTechniques({
            items: [
                { id: "i1", labels: { en: "A" }, family: "xrf" },
                { id: "i2", labels: { en: "B" }, family: "fors" },
                { id: "i3", labels: { en: "C" }, family: "xrf" },
            ],
        });
        expect(familiesOf([row("i1"), row("i2"), row("i3")])).toEqual([
            "fors",
            "xrf",
        ]);
    });

    it("keeps every family it meets when the server named none", () => {
        resetReference();
        expect(familiesOf([row("xrf"), row("zzz")])).toEqual(["xrf", "zzz"]);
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
            "1 instrument could not be used and was ignored.",
        );
        expect(droppedText({ fors: "i1" }, { fors: "i1" })).toBe("");
        expect(droppedText({ fors: "i1", xrf: "i2", raman: "i3" }, {})).toBe(
            "3 instruments could not be used and were ignored.",
        );
    });
});
