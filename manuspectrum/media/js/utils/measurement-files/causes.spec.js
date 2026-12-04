import { describe, expect, it } from "vitest";

import {
    CAUSE_UI,
    actionBody,
    byAnalysis,
    causeButtons,
    causeList,
    unknownCodes,
} from "./causes";

const cause = (name, actions, pending = 1) => ({
    cause: name,
    actions,
    pending,
    settled: 0,
});
const names = (buttons) => buttons.map((b) => b.action);

describe("CAUSE_UI", () => {
    it("has the seventeen causes with a type and no button on the terminal ones", () => {
        expect(Object.keys(CAUSE_UI)).toHaveLength(17);
        for (const ui of Object.values(CAUSE_UI)) {
            expect(ui.type).toHaveLength(2);
        }
        for (const name of [
            "in_database",
            "not_measure",
            "lab_csv_set_aside",
            "csv_contract",
        ]) {
            expect(CAUSE_UI[name].buttons).toEqual([]);
        }
    });

    it("marks the mint button of each cause", () => {
        const mint = (name) =>
            CAUSE_UI[name].buttons.filter((b) => b.style === "mint").length;
        expect(mint("already_provided")).toBe(1);
        expect(mint("no_display")).toBe(1);
        expect(mint("format_vs_technique")).toBe(1);
        expect(mint("no_analysis")).toBe(0);
    });
});

describe("causeButtons", () => {
    it("keeps the actions the server lists, mint first on already_provided", () => {
        const buttons = causeButtons(
            cause("already_provided", ["add_anyway", "set_aside"], 3),
        );
        expect(names(buttons)).toEqual(["add_anyway", "set_aside"]);
        expect(buttons[0].style).toBe("mint");
    });

    it("no_display gives both apply_display buttons", () => {
        const buttons = causeButtons(cause("no_display", ["apply_display"]));
        expect(buttons).toHaveLength(2);
        expect(buttons.map((b) => b.params)).toEqual([{}, { none: true }]);
        expect(buttons.map((b) => b.kind)).toEqual(["display", "apply"]);
    });

    it("a terminal or unknown cause has none", () => {
        expect(causeButtons(cause("in_database", []))).toEqual([]);
        expect(causeButtons(cause("csv_contract", ["set_aside"]))).toEqual([]);
        expect(causeButtons(cause("mystery", ["set_aside"]))).toEqual([]);
    });

    it("drops what the server does not list", () => {
        expect(
            names(causeButtons(cause("unreadable_raw", ["set_aside"]))),
        ).toEqual(["set_aside"]);
    });

    it("assign at cause level only for one pending file", () => {
        const actions = ["keep_replicas", "assign", "set_aside"];
        expect(names(causeButtons(cause("same_target", actions, 3)))).toEqual([
            "keep_replicas",
            "set_aside",
        ]);
        expect(
            names(
                causeButtons(
                    cause("other_shelfmark", ["assign", "set_aside"], 3),
                ),
            ),
        ).toEqual(["set_aside"]);
        expect(
            names(causeButtons(cause("near_name", ["validate", "assign"], 2))),
        ).toEqual(["validate"]);
        expect(
            names(causeButtons(cause("near_name", ["validate", "assign"], 1))),
        ).toEqual(["validate", "assign"]);
        expect(
            names(
                causeButtons(cause("no_analysis", ["assign", "set_aside"], 1)),
            ),
        ).toContain("assign");
    });

    it("no_analysis offers to create an analysis after choosing one", () => {
        const buttons = causeButtons(
            cause("no_analysis", ["assign", "set_aside"], 3),
        );
        expect(buttons.map((b) => b.kind)).toEqual([
            "analysis",
            "create",
            "apply",
        ]);
        expect(buttons[1].label[1]).toBe("Create an analysis…");
    });

    it("to_confirm offers to validate, to choose another analysis and to set aside", () => {
        const actions = ["validate", "assign", "set_aside"];
        const one = causeButtons(cause("to_confirm", actions, 1));
        expect(names(one)).toEqual(["validate", "assign", "set_aside"]);
        expect(one[0].style).toBe("mint");
        expect(one[0].label[1]).toBe("Validate");
        expect(one[1].label[1]).toBe("Choose another analysis…");
        expect(names(causeButtons(cause("to_confirm", actions, 4)))).toEqual([
            "validate",
            "set_aside",
        ]);
        expect(CAUSE_UI.to_confirm.type[1]).toBe("To confirm");
    });

    it("without a proposal, near_name only asks to choose an analysis", () => {
        const [only, ...rest] = causeButtons(cause("near_name", ["assign"], 1));
        expect(rest).toEqual([]);
        expect(only.label[1]).toBe("Choose an analysis…");
        const [, other] = causeButtons(
            cause("near_name", ["validate", "assign"], 1),
        );
        expect(other.label[1]).toBe("Choose another analysis…");
    });

    it("assign stays at any count for no_analysis and format_vs_technique", () => {
        expect(
            names(
                causeButtons(cause("no_analysis", ["assign", "set_aside"], 3)),
            ),
        ).toEqual(["assign", "assign", "set_aside"]);
        expect(
            names(
                causeButtons(
                    cause(
                        "format_vs_technique",
                        ["assign", "apply_display", "raw_only"],
                        3,
                    ),
                ),
            ),
        ).toEqual(["assign", "apply_display", "raw_only"]);
    });

    it("returns copies the caller may change", () => {
        const first = causeButtons(cause("no_display", ["apply_display"]));
        first[1].params.none = false;
        expect(CAUSE_UI.no_display.buttons[1].params).toEqual({ none: true });
    });

    it("validate_codes opens the code table", () => {
        const [codes] = causeButtons(
            cause("unknown_codes", ["validate_codes", "set_aside"]),
        );
        expect(codes.kind).toBe("codes");
    });
});

describe("causeList", () => {
    const causes = [
        ...Array.from({ length: 7 }, (_, i) => ({
            cause: `p${i}`,
            pending: 1,
        })),
        { cause: "s0", pending: 0 },
        { cause: "s1", pending: 0 },
    ];

    it("shows five and counts the rest", () => {
        const list = causeList(causes, { showAll: false });
        expect(list.shown).toHaveLength(5);
        expect(list.hiddenCount).toBe(2);
    });

    it("shows all on request or when few", () => {
        expect(causeList(causes, { showAll: true }).shown).toHaveLength(7);
        expect(causeList(causes, { showAll: true }).hiddenCount).toBe(0);
        expect(causeList(causes.slice(0, 2), {}).hiddenCount).toBe(0);
        expect(causeList(causes, { limit: 3 }).shown).toHaveLength(3);
    });
});

describe("unknownCodes", () => {
    const token = (piece) => ({ piece, meaning: "unknown_code" });

    it("merges ignoring case and keeps the first spelling", () => {
        const rows = [
            { tokens: [token("Ffsc"), { piece: "f1", meaning: "folio" }] },
            { tokens: [token("Ffsc"), token("Xz")] },
            { tokens: [token("ffsc")] },
        ];
        expect(unknownCodes(rows)).toEqual([
            { code: "Ffsc", count: 3 },
            { code: "Xz", count: 1 },
        ]);
    });

    it("is empty without unknown tokens", () => {
        expect(unknownCodes([{ tokens: [] }, {}])).toEqual([]);
    });
});

describe("byAnalysis", () => {
    it("groups by analysis, the rows without one last", () => {
        const a = { id: "a", label: "A" };
        const b = { id: "b", label: "B" };
        const rows = [
            { id: 1, analysis: a },
            { id: 2, analysis: null },
            { id: 3, analysis: b },
            { id: 4, analysis: a },
        ];
        const groups = byAnalysis(rows);
        expect(
            groups.map((g) => [g.analysis && g.analysis.id, g.rows.length]),
        ).toEqual([
            ["a", 2],
            ["b", 1],
            [null, 1],
        ]);
    });
});

describe("actionBody", () => {
    it("copies the button params", () => {
        expect(
            actionBody({ action: "apply_display", params: { none: true } }, [
                "i1",
            ]),
        ).toEqual({
            action: "apply_display",
            item_ids: ["i1"],
            params: { none: true },
        });
        expect(actionBody({ action: "set_aside" }, ["i1"]).params).toEqual({});
    });

    it("validate_codes sends no items and the code map", () => {
        expect(
            actionBody({ action: "validate_codes", params: {} }, ["i1"], {
                Ffsc: "fors",
            }),
        ).toEqual({
            action: "validate_codes",
            item_ids: [],
            params: { Ffsc: "fors" },
        });
    });
});
