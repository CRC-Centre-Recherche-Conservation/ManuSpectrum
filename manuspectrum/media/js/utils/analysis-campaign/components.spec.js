import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    choiceFrom,
    createError,
    decisionBody,
    defaultName,
    groupRows,
    selectOptions,
    selectValue,
} from "./components";
import { resetReference, setFields } from "../measurement-files/reference";

beforeEach(() => {
    resetReference();
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

const c = (value) => ({
    value,
    degree: "read",
    source: "name",
    conflict: false,
});
const row = (n, word, folio = "12r", extra = {}) => ({
    id: `r${n}`,
    group: word ? `${folio || "-"}|${word.toLowerCase()}` : null,
    position: n,
    key: `k${n}`,
    origin: "sources",
    state: "ready",
    cells: {
        code: c(`FORS${n}`),
        ...(folio ? { folio: c(folio) } : {}),
        ...(word ? { word: c(word) } : {}),
    },
    files: [],
    ...extra,
});

const targets = {
    components: [
        { id: "c1", name: "Red, 12r" },
        { id: "c2", name: "Blue, 12r" },
    ],
    samples: [],
    component_types: [
        { id: "t1", labels: { en: "Pigment", fr: "Pigment" } },
        { id: "t2", labels: { en: "Support", fr: "Support" } },
    ],
    colours: [{ id: "k1", labels: { en: "Red", fr: "Rouge" } }],
};

describe("groupRows", () => {
    const rows = [
        row(1, "Red"),
        row(2, "Red"),
        row(3, "Blue"),
        row(4, "Gold"),
        row(5, "Green", "40v"),
        row(6, "Red", "12r", { origin: "existing", group: null }),
    ];
    const notices = [
        { kind: "technique", key: "fors", rows: [], detail: {} },
        {
            kind: "component",
            key: "12r|red",
            rows: ["k1", "k2"],
            detail: {
                folio: "12r",
                word: "Red",
                proposals: [
                    { component: "c1", reason: "zone", name: "Red, 12r" },
                ],
            },
        },
        {
            kind: "component",
            key: "40v|green",
            rows: ["k5"],
            detail: { folio: "40v", word: "Green", proposals: [] },
        },
    ];
    const options = {
        components: {
            "12r|blue": { action: "existing", component: "c2" },
            "12r|gold": { action: "document" },
            "9v|ghost": { action: "document" },
        },
    };

    it("lists the undecided groups first, then the decided ones in the rows' order", () => {
        const lines = groupRows(notices, [], options, targets, rows);
        expect(lines.map((line) => line.key)).toEqual([
            "12r|red",
            "40v|green",
            "12r|blue",
            "12r|gold",
        ]);
        expect(lines.map((line) => line.decided)).toEqual([
            false,
            false,
            true,
            true,
        ]);
    });

    it("names the measurements of each group and leaves out a group no row holds", () => {
        const lines = groupRows(notices, [], options, targets, rows);
        expect(lines[0]).toMatchObject({
            folio: "12r",
            word: "Red",
            codes: ["FORS1", "FORS2"],
            choice: null,
        });
        expect(lines.some((line) => line.key === "9v|ghost")).toBe(false);
    });

    it("gives each line its reason", () => {
        const lines = groupRows(notices, [], options, targets, rows);
        expect(lines[0].why).toBe(
            "the Annotate-On point lies within this component's zone",
        );
        expect(lines[1].why).toBe("no component recognised");
        expect(lines[2].why).toBe("chosen manually");
        const byName = groupRows(
            [
                {
                    ...notices[1],
                    detail: {
                        ...notices[1].detail,
                        proposals: [{ component: "c1", reason: "name" }],
                    },
                },
            ],
            [],
            {},
            targets,
            rows,
        );
        expect(byName[0].why).toBe("component recognised by its name");
    });

    it("carries what a decided group chose, and the words for it", () => {
        const lines = groupRows(notices, [], options, targets, rows);
        expect(lines[2].choice).toEqual({
            action: "existing",
            component: "c2",
        });
        expect(lines[2].label).toBe("Blue, 12r");
        expect(lines[3].choice).toEqual({ action: "document" });
        expect(lines[3].label).toBe("Whole document");
        const created = groupRows(
            [],
            [],
            {
                components: {
                    "12r|blue": {
                        action: "create",
                        name: { en: "Blue", fr: "Bleu" },
                        type: "t1",
                        colour: null,
                    },
                },
            },
            targets,
            rows,
        );
        expect(created[0].label).toBe("to create: Blue");
    });

    it("reads a row's group off the row, whatever its cells say", () => {
        const moved = row(1, "Red", "12r", { group: "40v|gold" });
        const lines = groupRows(
            [],
            [],
            { components: { "40v|gold": { action: "document" } } },
            targets,
            [moved],
        );
        expect(lines.map((line) => line.key)).toEqual(["40v|gold"]);
        expect(lines[0].codes).toEqual(["FORS1"]);
        expect(groupRows([], [], options, targets, [moved])).toEqual([]);
    });

    it("lets the groups the server lists as decided be changed, the others not", () => {
        const decided = [
            {
                key: "12r|blue",
                rows: ["k3"],
                decision: { action: "existing", component: "c2" },
            },
        ];
        const lines = groupRows(notices, decided, options, targets, rows);
        const byKey = Object.fromEntries(lines.map((l) => [l.key, l]));
        expect(byKey["12r|blue"]).toMatchObject({
            decided: true,
            changeable: true,
            choice: { action: "existing", component: "c2" },
            label: "Blue, 12r",
        });
        expect(byKey["12r|gold"]).toMatchObject({
            decided: true,
            changeable: false,
        });
        expect(byKey["12r|red"].changeable).toBe(false);
    });

    it("shows the server's choice for a changeable group, not the options'", () => {
        const decided = [
            {
                key: "12r|blue",
                rows: ["k3"],
                decision: { action: "document" },
            },
        ];
        const [line] = groupRows([], decided, { components: {} }, targets, [
            rows[2],
        ]);
        expect(line).toMatchObject({
            key: "12r|blue",
            changeable: true,
            choice: { action: "document" },
        });
    });

    it("works without notices, options or rows", () => {
        expect(groupRows([], [], {}, targets, [])).toEqual([]);
        expect(
            groupRows(undefined, undefined, undefined, targets, undefined),
        ).toEqual([]);
    });
});

describe("decisionBody", () => {
    it("sends an existing component", () => {
        expect(
            decisionBody("12r|red", { action: "existing", component: "c1" }),
        ).toEqual({
            kind: "component",
            key: "12r|red",
            action: "existing",
            value: "c1",
        });
    });

    it("sends the whole document with no value", () => {
        expect(decisionBody("12r|red", { action: "document" })).toEqual({
            kind: "component",
            key: "12r|red",
            action: "document",
        });
    });

    it("sends a creation with both names, the type and the colour or null", () => {
        expect(
            decisionBody("12r|red", {
                action: "create",
                name: { en: " Red ", fr: "Rouge" },
                type: "t1",
                colour: "",
            }),
        ).toEqual({
            kind: "component",
            key: "12r|red",
            action: "create",
            value: {
                name: { en: "Red", fr: "Rouge" },
                type: "t1",
                colour: null,
            },
        });
        expect(
            decisionBody("k", {
                action: "create",
                name: { en: "a", fr: "b" },
                type: "t1",
                colour: "k1",
            }).value.colour,
        ).toBe("k1");
    });

    it("sends one name per language of the site, whatever they are", () => {
        setFields({ languages: ["en", "fr", "de"] });
        const body = decisionBody("k", {
            action: "create",
            name: { en: "Red", fr: "Rouge", de: " Rot " },
            type: "t1",
        });
        expect(body.value.name).toEqual({ en: "Red", fr: "Rouge", de: "Rot" });
    });

    it("refuses an action it does not know", () => {
        expect(() => decisionBody("k", { action: "merge" })).toThrow();
    });
});

describe("createError", () => {
    const draft = (extra = {}) => ({
        name: { en: "Red", fr: "Rouge" },
        type: "t1",
        colour: "",
        ...extra,
    });

    it("asks for a name in every language the site has", () => {
        setFields({
            languages: [{ code: "en" }, { code: "fr" }, { code: "de" }],
        });
        expect(createError(draft())).toBe("Every name is required.");
        expect(
            createError(draft({ name: { en: "Red", fr: "Rouge", de: "Rot" } })),
        ).toBeNull();
    });

    it("words the missing name by the number of languages", () => {
        setFields({ languages: [{ code: "en" }] });
        expect(createError(draft({ name: { en: "" } }))).toBe(
            "The name is required.",
        );
    });

    it("accepts a complete draft", () => {
        expect(createError(draft())).toBeNull();
    });

    it("needs both names and a type", () => {
        expect(createError(draft({ name: { en: "", fr: "Rouge" } }))).toBe(
            "Both names are required.",
        );
        expect(createError(draft({ name: { en: "Red", fr: "  " } }))).toBe(
            "Both names are required.",
        );
        expect(createError(draft({ type: "" }))).toBe(
            "Choose a type for the new component.",
        );
        expect(createError(undefined)).toBe("Both names are required.");
    });
});

describe("defaultName and the select", () => {
    const line = {
        key: "12r|red",
        folio: "12r",
        word: "Red",
        choice: null,
        proposals: [],
    };

    it("prefills the name as the word and the folio", () => {
        expect(defaultName(line)).toBe("Red - 12r");
        expect(defaultName({ ...line, folio: null })).toBe("Red");
    });

    it("lists the placeholder, the proposed components first, the others, then create and the document", () => {
        const proposed = {
            ...line,
            proposals: [{ component: "c2", reason: "name" }],
        };
        const options = selectOptions(proposed, targets);
        expect(options.map((option) => option.value)).toEqual([
            "",
            "component:c2",
            "component:c1",
            "create",
            "document",
        ]);
        expect(options[1].label).toBe("Blue, 12r");
        expect(options[3].label).toBe("+ Create “Red - 12r”");
        expect(options[4].label).toBe("Whole document");
        expect(options[0].label).toBe("Choose a component…");
    });

    it("reads and writes the value of the select", () => {
        expect(selectValue(line)).toBe("");
        expect(
            selectValue({
                ...line,
                choice: { action: "existing", component: "c1" },
            }),
        ).toBe("component:c1");
        expect(selectValue({ ...line, choice: { action: "create" } })).toBe(
            "create",
        );
        expect(selectValue({ ...line, choice: { action: "document" } })).toBe(
            "document",
        );
        expect(choiceFrom("component:c1")).toEqual({
            action: "existing",
            component: "c1",
        });
        expect(choiceFrom("document")).toEqual({ action: "document" });
        expect(choiceFrom("create")).toEqual({ action: "create" });
        expect(choiceFrom("")).toBeNull();
    });
});
