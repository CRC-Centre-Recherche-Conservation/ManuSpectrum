import { describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    afterSentence,
    listText,
    ctaLinks,
    deleteNotice,
    heroTitle,
    noAnalysisRows,
    notWrittenRows,
    phaseNote,
    pillOf,
    summaryMetrics,
    namesLine,
} from "./summary-step";

const written = { raw_files: 3, csv_files: 4, tiles: 7, analyses: 2 };

describe("pillOf", () => {
    it("is done when nothing was left out and nothing failed", () => {
        const pill = pillOf(
            { written, review: { aside: 0, no_analysis: 0 } },
            { failed: 0, kept: 0 },
        );
        expect(pill).toEqual({
            warning: false,
            neutral: false,
            label: "Done",
        });
    });

    it.each([
        [{ review: { aside: 0, no_analysis: 0 } }, { failed: 1, kept: 0 }],
        [{ review: { aside: 0, no_analysis: 0 } }, { failed: 0, kept: 1 }],
        [{ review: { aside: 2, no_analysis: 0 } }, { failed: 1, kept: 0 }],
    ])("warns for %j %j", (summary, counts) => {
        expect(pillOf(summary, counts)).toEqual({
            warning: true,
            neutral: false,
            label: "With warnings",
        });
    });

    it.each([
        [{ review: { aside: 1, no_analysis: 0 } }],
        [{ review: { aside: 0, no_analysis: 2 } }],
        [{ review: { aside: 3, no_analysis: 2 } }],
    ])(
        "is neutral and leaves the count of files left out to its tile: %j",
        (summary) => {
            expect(pillOf(summary, { failed: 0, kept: 0 })).toEqual({
                warning: false,
                neutral: true,
                label: "Done",
            });
        },
    );
});

describe("summaryMetrics", () => {
    it("reads what was written and what was not", () => {
        const metrics = summaryMetrics(
            { written, review: { aside: 2, no_analysis: 1 } },
            { failed: 1 },
        );
        expect(metrics.map((m) => [m.key, m.value])).toEqual([
            ["csv", 4],
            ["raw", 3],
            ["analyses", 2],
            ["aside", 3],
            ["errors", 1],
        ]);
    });

    it("tones « not written » as a warning only when files failed", () => {
        const tone = (counts) =>
            summaryMetrics(
                { written, review: { aside: 2, no_analysis: 0 } },
                counts,
            ).find((m) => m.key === "aside").tone;
        expect(tone({ failed: 0 })).toBe("plain");
        expect(tone({ failed: 1 })).toBe("warn");
    });
});

describe("rows", () => {
    const rows = [
        {
            name: "a",
            cause: "no_analysis",
            decision: "pending",
            state: "prepared",
        },
        {
            name: "b",
            cause: "no_analysis",
            decision: "aside",
            state: "prepared",
        },
        {
            name: "c",
            cause: "no_analysis",
            decision: "ready",
            state: "written",
        },
        { name: "d", cause: "", decision: "aside", state: "prepared" },
        { name: "e", cause: "", decision: "ready", state: "failed" },
        { name: "f", cause: "", decision: "ready", state: "written" },
    ];

    it("lists the files without analysis that were not written", () => {
        expect(noAnalysisRows(rows).map((r) => r.name)).toEqual(["a", "b"]);
    });

    it("lists the others set aside or failed, never twice", () => {
        expect(notWrittenRows(rows).map((r) => r.name)).toEqual(["d", "e"]);
    });
});

describe("listText", () => {
    it("is one path per line", () => {
        const rows = [
            { name: "a.asd", relative_dir: "" },
            { name: "b.asd", relative_dir: "f1" },
        ];
        expect(listText(rows)).toBe("a.asd\nf1/b.asd");
        expect(listText([])).toBe("");
    });
});

describe("sentences", () => {
    it("tells how many analyses are complete now", () => {
        expect(afterSentence({ after: 5, total: 9, before: 2 })).toBe(
            "The document now has 5 complete analyses out of 9 (instead of 2).",
        );
        expect(afterSentence({ after: 1, total: 9, before: 0 })).toBe(
            "The document now has 1 complete analysis out of 9 (instead of 0).",
        );
        expect(afterSentence(null)).toBe("");
    });

    it("leaves out « instead of » when the count did not change", () => {
        expect(afterSentence({ after: 145, total: 169, before: 145 })).toBe(
            "The document has 145 complete analyses out of 169.",
        );
        expect(afterSentence({ after: 1, total: 9, before: 1 })).toBe(
            "The document has 1 complete analysis out of 9.",
        );
    });

    it("explains what « Delete » removes", () => {
        expect(deleteNotice(7)).toContain("the 7 file entries");
        expect(deleteNotice(1)).toContain("the 1 file entry ");
    });

    it("titles the hero with the document", () => {
        expect(heroTitle("Codex 1")).toBe("Import completed: Codex 1");
        expect(heroTitle("")).toBe("Import completed");
    });

    it("says why the summary is not final", () => {
        expect(phaseNote("writing").step).toBe("run");
        expect(phaseNote("undone").step).toBeNull();
        expect(phaseNote("undone").text).toBe("This import has been deleted.");
        expect(phaseNote("written")).toBeNull();
    });
});

describe("ctaLinks", () => {
    const urls = {
        resourceReport: "/en/report/",
        explorer: "/en/discover",
        plugin: (name) => `/en/plugins/${name}`,
    };

    it("links the sheet, the curves and another document", () => {
        expect(ctaLinks("d1", urls).map((c) => c.href)).toEqual([
            "/en/report/d1",
            "/en/discover?doc=d1",
            "/en/plugins/measurement-files-workflow",
        ]);
    });

    it("offers the campaign, with the document, only when the server lists it", () => {
        const keys = (workflows) =>
            ctaLinks("d1", { ...urls, workflows }).map((c) => c.key);
        expect(keys(undefined)).not.toContain("campaign");
        expect(keys([])).not.toContain("campaign");
        expect(keys(["analysis-campaign-workflow"])).toContain("campaign");
        const found = ctaLinks("d 1", {
            ...urls,
            workflows: ["analysis-campaign-workflow"],
        }).find((c) => c.key === "campaign");
        expect(found.href).toBe(
            "/en/plugins/analysis-campaign-workflow?document=d%201",
        );
    });

    it("keeps only the new batch when the document is unknown", () => {
        expect(ctaLinks(null, urls).map((c) => c.key)).toEqual(["again"]);
    });
});

describe("namesLine", () => {
    it("lists the first names and ends on an ellipsis when more follow", () => {
        expect(namesLine(["a", "b"])).toBe("a, b");
        expect(namesLine(["a", "b", "c", "d"])).toBe("a, b, c, d");
        expect(namesLine(["a", "b", "c", "d", "e"])).toBe("a, b, c, d…");
        expect(namesLine(["a", "b", "c"], 2)).toBe("a, b…");
    });
});
