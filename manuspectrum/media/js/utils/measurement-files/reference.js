import arches from "arches";
import ko from "knockout";

import { t } from "../i18n";

/**
 * What the server says about itself and both lab workflows show: the technique
 * families and their words, the site's languages, the sizes it enforces and
 * the technique list. `GET fields` (and `GET techniques` without a family)
 * fill it once per page through `loadReference`; every reader falls back to
 * the value it had before the server sent it, so an older server still works.
 */

const FALLBACK = {
    languages: ["en", "fr"],
    imageMaxBytes: 100 * 1024 * 1024,
    bulkMax: 500,
    decisionKeyMax: 200,
    stagingDays: 30,
};

const empty = () => ({
    families: {},
    languages: null,
    techniques: [],
    limits: {},
});

let reference = empty();

// Readers touch it, so a computed that read a label before the reference loaded is evaluated again once it has.
const version = ko.observable(0);
const changed = () => version(version.peek() + 1);

/** Forgets everything (specs). */
export const resetReference = () => {
    reference = empty();
    changed();
};

const codeOf = (entry) => {
    const code = Array.isArray(entry)
        ? entry[0]
        : entry && typeof entry === "object"
          ? entry.code
          : entry;
    return typeof code === "string" && code ? code.split("-")[0] : null;
};

const nameOfLanguage = (entry) => {
    if (Array.isArray(entry)) return entry[1] || null;
    return entry && typeof entry === "object" ? entry.name || null : null;
};

const count = (value) =>
    Number.isFinite(value) && value > 0 ? Number(value) : null;

/** Keeps what a `GET fields` answer carries; a key it lacks leaves the fallback in force. */
export const setFields = (fields) => {
    const answer = fields && typeof fields === "object" ? fields : {};
    const families =
        answer.families && typeof answer.families === "object"
            ? answer.families
            : {};
    const languages = Array.isArray(answer.languages)
        ? answer.languages.filter((entry) => codeOf(entry))
        : null;
    reference = {
        ...reference,
        families,
        languages: languages && languages.length ? languages : null,
        limits: {
            imageMaxBytes: count(answer.image_max_bytes),
            bulkMax: count(answer.bulk_max),
            decisionKeyMax: count(answer.decision_key_max),
            stagingDays: count(answer.staging_days),
        },
    };
    changed();
};

/** Keeps the technique list in the server's order (`GET techniques`, no family). */
export const setTechniques = (answer) => {
    const items = Array.isArray(answer && answer.items) ? answer.items : [];
    reference = {
        ...reference,
        techniques: items.filter((item) => item && item.id),
    };
    changed();
};

/** The page language's base code (`fr-FR` gives `fr`). */
export const pageLanguage = () =>
    String(arches.activeLanguage || "en").split("-")[0];

/** The codes of the site's languages, in the server's order. */
export const languageCodes = () => {
    version();
    return (reference.languages || FALLBACK.languages).map(codeOf);
};

/** The name the server gave to a language, `null` when it gave none. */
export const languageName = (code) => {
    version();
    const found = (reference.languages || []).find(
        (entry) => codeOf(entry) === code,
    );
    return found ? nameOfLanguage(found) : null;
};

const KNOWN_NAMES = {
    en: ["mfLangEnglish", "English"],
    fr: ["mfLangFrench", "French"],
};

/** The name of a language: the server's, else the page's word for the two it has always shipped, else its code. */
export const languageLabel = (code) => {
    const named = languageName(code);
    if (named) return named;
    const known = Object.prototype.hasOwnProperty.call(KNOWN_NAMES, code)
        ? KNOWN_NAMES[code]
        : null;
    return known ? t(known[0], known[1]) : String(code).toUpperCase();
};

/** The language to show a language map in: the page's when the site has it, else the first. */
export const shownLanguage = () => {
    const codes = languageCodes();
    return codes.includes(pageLanguage()) ? pageLanguage() : codes[0];
};

/**
 * A language map (`{en, fr}`, or an entry holding `labels`) in *first* (the
 * page language by default), then in the site's languages in order, `""` when
 * it has none.
 */
export const textIn = (map, first = pageLanguage()) => {
    const texts = (map && map.labels) || map || {};
    for (const code of [first, ...languageCodes()]) {
        if (texts[code]) return texts[code];
    }
    return "";
};

/** The families the server named, in its order. */
export const familyKeys = () => {
    version();
    return Object.keys(reference.families);
};

/** The word of a family in the page language, `null` for a family the server did not name. */
export const familyName = (key) => {
    version();
    const entry = reference.families[key];
    return entry && typeof entry === "object" ? textIn(entry) || null : null;
};

/** The technique list items: `[{id, label, family}]` in the server's order, labelled in the page language. */
export const techniqueItems = () => {
    version();
    return reference.techniques.map((item) => ({
        id: item.id,
        label: textIn(item.labels) || item.id,
        family: item.family || null,
    }));
};

/** The label of a technique list item, `null` for an id the list does not hold. */
export const techniqueName = (id) => {
    version();
    const found = reference.techniques.find((item) => item.id === id);
    return found ? textIn(found.labels) || found.id : null;
};

export const imageMaxBytes = () =>
    reference.limits.imageMaxBytes || FALLBACK.imageMaxBytes;
export const bulkMax = () => reference.limits.bulkMax || FALLBACK.bulkMax;
export const decisionKeyMax = () =>
    reference.limits.decisionKeyMax || FALLBACK.decisionKeyMax;
export const stagingDays = () =>
    reference.limits.stagingDays || FALLBACK.stagingDays;

/**
 * Reads `GET fields` and the whole technique list once per store (the
 * *store*'s `memo`), whichever step asks first; resolves when both are read
 * or have failed. A failed read leaves the fallbacks.
 */
export const loadReference = (store, api) =>
    store.memo("reference", async () => {
        const [fields, techniques] = await Promise.allSettled([
            store.memo("fields", () => api.fields()),
            typeof api.techniques === "function"
                ? store.memo("techniques:all", () => api.techniques())
                : Promise.resolve(null),
        ]);
        if (fields.status === "fulfilled") setFields(fields.value);
        if (techniques.status === "fulfilled" && techniques.value) {
            setTechniques(techniques.value);
        }
    });
