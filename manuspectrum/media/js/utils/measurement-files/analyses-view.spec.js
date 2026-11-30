import { describe, expect, it } from "vitest";

import { ANALYSIS_FILTERS, afterLine, filterAnalyses } from "./analyses-view";

const analyses = [
    { id: "a", incoming: [], after: "complete" },
    { id: "b", incoming: [1], after: "complete" },
    { id: "c", incoming: [1, 2], after: "raw_without_csv" },
    { id: "d", incoming: [], after: "without_file" },
];
const ids = (list) => list.map((a) => a.id);

describe("filterAnalyses", () => {
    it("lists four filters", () => {
        expect(ANALYSIS_FILTERS).toEqual([
            "all",
            "receives",
            "several",
            "still_empty",
        ]);
    });

    it("keeps what each filter says", () => {
        expect(ids(filterAnalyses(analyses, "all"))).toEqual([
            "a",
            "b",
            "c",
            "d",
        ]);
        expect(ids(filterAnalyses(analyses, "receives"))).toEqual(["b", "c"]);
        expect(ids(filterAnalyses(analyses, "several"))).toEqual(["c"]);
        expect(ids(filterAnalyses(analyses, "still_empty"))).toEqual(["d"]);
    });
});

describe("afterLine", () => {
    it("renames the totals", () => {
        expect(
            afterLine({ analyses: 12, complete_before: 4, complete_after: 9 }),
        ).toEqual({ after: 9, total: 12, before: 4 });
    });
});
