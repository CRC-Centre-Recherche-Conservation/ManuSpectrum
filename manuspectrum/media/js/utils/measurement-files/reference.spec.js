import ko from "knockout";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    bulkMax,
    decisionKeyMax,
    familyKeys,
    familyName,
    imageMaxBytes,
    languageCodes,
    languageLabel,
    loadReference,
    resetReference,
    setFields,
    setTechniques,
    shownLanguage,
    stagingDays,
    techniqueItems,
    techniqueName,
    textIn,
} from "./reference";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
    resetReference();
});

describe("what the server did not say", () => {
    it("keeps the values the pages held before the server stated them", () => {
        expect(imageMaxBytes()).toBe(100 * 1024 * 1024);
        expect(bulkMax()).toBe(500);
        expect(decisionKeyMax()).toBe(200);
        expect(stagingDays()).toBe(30);
        expect(languageCodes()).toEqual(["en", "fr"]);
        expect(familyKeys()).toEqual([]);
        expect(techniqueItems()).toEqual([]);
    });

    it("ignores a limit that is not a positive number", () => {
        setFields({ bulk_max: "many", staging_days: 0, image_max_bytes: -1 });
        expect([bulkMax(), stagingDays(), imageMaxBytes()]).toEqual([
            500,
            30,
            100 * 1024 * 1024,
        ]);
    });
});

describe("setFields", () => {
    it("takes the limits, the families and the languages the server states", () => {
        setFields({
            image_max_bytes: 5 * 1024 * 1024,
            bulk_max: 50,
            decision_key_max: 80,
            staging_days: 7,
            families: { fors: { en: "FORS", fr: "FORS fr" }, tl: { en: "TL" } },
            languages: ["en", "fr", "de"],
        });
        expect(imageMaxBytes()).toBe(5 * 1024 * 1024);
        expect([bulkMax(), decisionKeyMax(), stagingDays()]).toEqual([
            50, 80, 7,
        ]);
        expect(familyKeys()).toEqual(["fors", "tl"]);
        expect(languageCodes()).toEqual(["en", "fr", "de"]);
    });

    it("reads a language given as a code, an object or a pair, and its name", () => {
        setFields({
            languages: [
                "en",
                { code: "fr-FR", name: "Français" },
                ["de", "Deutsch"],
            ],
        });
        expect(languageCodes()).toEqual(["en", "fr", "de"]);
        expect(languageLabel("de")).toBe("Deutsch");
        expect(languageLabel("en")).toBe("English");
        expect(languageLabel("es")).toBe("ES");
    });

    it("words a family in the page language, then in the others", () => {
        setFields({ families: { tl: { en: "TL" }, xrd: { fr: "DRX" } } });
        mocked.default.activeLanguage = "fr-FR";
        expect(familyName("xrd")).toBe("DRX");
        expect(familyName("tl")).toBe("TL");
        expect(familyName("unknown")).toBeNull();
    });
});

describe("languages", () => {
    it("shows a language map in the page language when the site has it, else in the first", () => {
        setFields({ languages: ["en", "fr"] });
        mocked.default.activeLanguage = "fr";
        expect(shownLanguage()).toBe("fr");
        expect(textIn({ en: "red", fr: "rouge" })).toBe("rouge");
        mocked.default.activeLanguage = "de";
        expect(shownLanguage()).toBe("en");
        expect(textIn({ fr: "rouge" })).toBe("rouge");
        expect(textIn({ labels: { en: "red" } })).toBe("red");
        expect(textIn(null)).toBe("");
    });

    it("follows a language the site adds", () => {
        setFields({ languages: ["en", "fr", "de"] });
        mocked.default.activeLanguage = "de";
        expect(textIn({ en: "red", de: "rot" })).toBe("rot");
        expect(shownLanguage()).toBe("de");
    });
});

describe("the technique list", () => {
    const items = [
        { id: "b", labels: { en: "Beta", fr: "Bêta" }, family: "xrf" },
        { id: "a", labels: { en: "Alpha" }, family: null },
    ];

    it("keeps the server's order and labels each item in the page language", () => {
        setTechniques({ items });
        mocked.default.activeLanguage = "fr";
        expect(techniqueItems()).toEqual([
            { id: "b", label: "Bêta", family: "xrf" },
            { id: "a", label: "Alpha", family: null },
        ]);
        expect(techniqueName("b")).toBe("Bêta");
        expect(techniqueName("zzz")).toBeNull();
    });
});

describe("loadReference", () => {
    const storeOf = () => {
        const memos = new Map();
        return {
            memo: (key, load) => {
                if (!memos.has(key)) {
                    memos.set(
                        key,
                        Promise.resolve()
                            .then(load)
                            .catch((error) => {
                                memos.delete(key);
                                throw error;
                            }),
                    );
                }
                return memos.get(key);
            },
        };
    };

    it("reads the fields and the whole technique list once", async () => {
        const store = storeOf();
        const api = {
            fields: vi.fn(async () => ({ bulk_max: 12, staging_days: 3 })),
            techniques: vi.fn(async () => ({
                items: [{ id: "t1", labels: { en: "One" }, family: "fors" }],
            })),
        };
        await loadReference(store, api);
        await loadReference(store, api);
        expect(api.fields).toHaveBeenCalledTimes(1);
        expect(api.techniques).toHaveBeenCalledTimes(1);
        expect(api.techniques).toHaveBeenCalledWith();
        expect(bulkMax()).toBe(12);
        expect(techniqueName("t1")).toBe("One");
    });

    it("keeps the fallbacks when a read fails, and never throws", async () => {
        const api = {
            fields: async () => {
                throw new Error("down");
            },
        };
        await expect(loadReference(storeOf(), api)).resolves.toBeUndefined();
        expect(bulkMax()).toBe(500);
    });
});

describe("an observable reference", () => {
    it("evaluates a label again once the reference has loaded", () => {
        const label = ko.pureComputed(() => techniqueName("t1") || "unknown");
        const seen = [];
        const subscription = label.subscribe((text) => seen.push(text));
        expect(label()).toBe("unknown");
        setTechniques({ items: [{ id: "t1", labels: { en: "One" } }] });
        expect(seen).toEqual(["One"]);
        subscription.dispose();
        label.dispose();
    });

    it("evaluates a family word again once the fields have loaded", () => {
        const word = ko.pureComputed(() => familyName("raman") || "raman");
        expect(word()).toBe("raman");
        setFields({ families: { raman: { en: "Raman" } } });
        expect(word()).toBe("Raman");
        word.dispose();
    });
});
