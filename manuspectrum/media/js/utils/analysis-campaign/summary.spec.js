import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    heroOf,
    links,
    metrics,
    phaseNote,
    draftsBreakdown,
    publishView,
    publishedLines,
    remains,
    resourceLinks,
    undoneView,
    deleteNotes,
} from "./summary";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

const made = (model, id, action = "created", row = "r1", name = "") => ({
    model,
    id,
    action,
    row,
    name,
});
const REPORT = {
    created: 3,
    completed: 1,
    files: 7,
    failed: 0,
    held: 0,
    resources: [
        made("analysis", "a1"),
        made("analysis", "a2"),
        made("analysis", "a3"),
        made("analysis", "a4", "completed"),
        made("sample", "s1"),
        made("component", "c1", "created", "r1", "Folio 12r"),
    ],
};
const WRITTEN = { state: "written" };

describe("heroOf", () => {
    it("titles the campaign with what it created and completed", () => {
        expect(heroOf(WRITTEN, REPORT, "Codex 1")).toEqual({
            title: "3 analyses created, 1 analysis completed",
            document: "Codex 1",
            pill: { warning: false, label: "Done" },
        });
    });

    it("uses the singular forms", () => {
        const hero = heroOf(
            WRITTEN,
            { ...REPORT, created: 1, completed: 1 },
            "",
        );
        expect(hero.title).toBe("1 analysis created, 1 analysis completed");
    });

    it("warns when a row or file failed or a file was held back", () => {
        expect(heroOf(WRITTEN, { ...REPORT, failed: 2 }, "").pill).toEqual({
            warning: true,
            label: "With warnings",
        });
        expect(heroOf(WRITTEN, { ...REPORT, held: 1 }, "").pill.warning).toBe(
            true,
        );
    });

    it("is null before the run is written or without a report", () => {
        expect(heroOf({ state: "review" }, REPORT, "")).toBeNull();
        expect(heroOf(WRITTEN, null, "")).toBeNull();
    });
});

describe("metrics", () => {
    const byKey = (list) => Object.fromEntries(list.map((m) => [m.key, m]));

    it("counts what the campaign created and the files", () => {
        const found = byKey(metrics(REPORT));
        expect(found.analyses.value).toBe(3);
        expect(found.components.value).toBe(1);
        expect(found.samples.value).toBe(1);
        expect(found.files.value).toBe(7);
        expect(found.failed.value).toBe(0);
        expect(found.analyses.tone).toBe("primary");
        expect(found.failed.tone).toBe("alert");
        expect(found.held).toBeUndefined();
    });

    it("keeps a metric with zero components", () => {
        const found = byKey(
            metrics({
                ...REPORT,
                resources: [made("analysis", "a1")],
            }),
        );
        expect(found.components.value).toBe(0);
        expect(found.samples.value).toBe(0);
    });

    it("words each tile's label for its count, in both languages", () => {
        const labels = (report) =>
            Object.fromEntries(metrics(report).map((m) => [m.key, m.label]));
        const one = {
            ...REPORT,
            resources: [made("analysis", "a1"), made("sample", "s1")],
            files: 1,
            held: 1,
        };
        expect(labels(one)).toMatchObject({
            analyses: "analysis created",
            samples: "sample created",
            components: "components created",
            files: "file added",
            held: "file not attached",
        });
        expect(labels(REPORT).analyses).toBe("analyses created");
        mocked.default.activeLanguage = "fr";
        mocked.default.translations = {
            acSumMetricSamplesOne: "échantillon créé",
            acSumMetricSamples: "échantillons créés",
            acSumMetricComponentsOne: "composant créé",
            acSumMetricComponents: "composants créés",
        };
        expect(labels(one)).toMatchObject({
            samples: "échantillon créé",
            components: "composant créé",
        });
        expect(labels(REPORT).samples).toBe("échantillon créé");
    });

    it("shows the files held back only when there are some", () => {
        const found = byKey(metrics({ ...REPORT, held: 2, failed: 1 }));
        expect(found.held).toMatchObject({ value: 2, tone: "warn" });
        expect(found.failed.value).toBe(1);
    });
});

describe("remains", () => {
    const rows = [
        {
            id: "r1",
            cells: { code: { value: "A" }, position: { value: null } },
        },
        {
            id: "r2",
            cells: { code: { value: "B" }, position: { value: { x: 1 } } },
        },
        { id: "r3", cells: { code: { value: "C" } } },
        {
            id: "r4",
            state: "failed",
            error: { code: "write_failed", label: "Could not be written" },
            cells: { code: { value: "D" } },
        },
    ];
    const resources = [
        made("analysis", "a1", "created", "r1"),
        made("analysis", "a2", "created", "r2"),
        made("analysis", "a3", "created", "r3"),
        made("analysis", "a4", "completed", "r1"),
    ];

    it("lists the created analyses without a position, the failed rows and the held files", () => {
        expect(
            remains({
                rows,
                resources,
                report: { failed: 1, held: 3 },
            }),
        ).toEqual([
            {
                key: "no_position",
                text: "2 analyses without a position",
            },
            {
                key: "failed",
                text: "1 measurement not recorded: D (Could not be written)",
            },
            {
                key: "held",
                text: "3 files not attached: already on their analysis",
            },
        ]);
    });

    it("reads a decided « no position » as a position, a placement as the server gave it", () => {
        const decided = [
            {
                id: "d1",
                placement: "none",
                cells: { position: { value: { shape: "none" } } },
            },
            {
                id: "d2",
                placement: "to_place",
                cells: { position: { value: null } },
            },
        ];
        expect(
            remains({
                rows: decided,
                resources: [
                    made("analysis", "a1", "created", "d1"),
                    made("analysis", "a2", "created", "d2"),
                ],
                report: {},
            }),
        ).toEqual([
            {
                key: "no_position",
                text: "1 analysis without a position",
            },
        ]);
    });

    it("counts the analyses created on the whole document, from the report", () => {
        expect(
            remains({
                rows: [rows[1]],
                resources: [resources[1]],
                report: { failed: 0, held: 0, whole_document: 3 },
            }),
        ).toEqual([
            {
                key: "whole_document",
                text: "3 analyses observe the whole document, not a component",
            },
        ]);
        expect(
            remains({
                rows: [],
                resources: [],
                report: { whole_document: 1 },
            })[0].text,
        ).toBe("1 analysis observes the whole document, not a component");
    });

    it("says nothing about the whole document for none, or an older report", () => {
        for (const report of [{ whole_document: 0 }, {}]) {
            expect(remains({ rows: [], resources: [], report })).toEqual([]);
        }
    });

    it("counts the notes to translate, with no link of their own", () => {
        const found = remains({
            rows: [],
            resources: [],
            report: { to_translate: 3 },
        }).find((line) => line.key === "to_translate");
        expect(found.text).toBe("3 notes to translate");
        expect(found.href).toBeUndefined();
        expect(
            remains({
                rows: [],
                resources: [],
                report: { to_translate: 1 },
            })[0].text,
        ).toBe("1 note to translate");
        expect(
            remains({ rows: [], resources: [], report: { to_translate: 0 } }),
        ).toEqual([]);
    });

    it("sends the line without a position to the image step, through whereTo", () => {
        const input = { rows, resources, report: {} };
        const line = (run) =>
            remains({ ...input, run }).find((l) => l.key === "no_position");
        expect(line({ state: "written", rowTotals: { total: 4 } }).step).toBe(
            "image",
        );
        expect(line({ state: "undone" }).step).toBeUndefined();
        expect(line(undefined).step).toBeUndefined();
    });

    it("says nothing when nothing remains", () => {
        expect(
            remains({
                rows: [rows[1]],
                resources: [resources[1]],
                report: { failed: 0, held: 0 },
            }),
        ).toEqual([]);
    });

    it("counts a failed file in the report without naming a row", () => {
        expect(
            remains({
                rows: [],
                resources: [],
                report: { failed: 2, held: 0 },
            }),
        ).toEqual([]);
    });
});

describe("publishView", () => {
    it("offers the button, with the number of drafts, to a reviewer", () => {
        expect(publishView({ can_publish: true, drafts: 4 })).toEqual({
            kind: "button",
            label: "Publish these 4 drafts",
        });
        expect(publishView({ can_publish: true, drafts: 1 }).label).toBe(
            "Publish this draft",
        );
    });

    it("names who can publish to anyone else", () => {
        expect(publishView({ can_publish: false, drafts: 4 })).toEqual({
            kind: "sentence",
            text: "Only a member of the « Resource Reviewer » group can publish these drafts.",
        });
        expect(publishView({ can_publish: true, drafts: 4 }, true)).toEqual({
            kind: "sentence",
            text: "Only a member of the « Resource Reviewer » group can publish these drafts.",
        });
    });

    it("shows nothing when no draft is left", () => {
        expect(publishView({ can_publish: true, drafts: 0 })).toBeNull();
        expect(publishView({ can_publish: false, drafts: 0 })).toBeNull();
        expect(publishView({ state: "written" })).toBeNull();
    });
});

describe("publishedLines", () => {
    it("says what moved and what was left", () => {
        expect(publishedLines({ published: 5, left: 2 })).toEqual([
            "5 drafts published",
            "2 left as they were",
        ]);
        expect(publishedLines({ published: 1, left: 0 })).toEqual([
            "1 draft published",
        ]);
    });
});

describe("links", () => {
    const urls = {
        resourceReport: "/en/report/",
        explorer: "/en/discover",
        plugin: (name) => `/en/plugins/${name}`,
        csv: "/api/analysis-batches/runs/r1/report?format=csv",
        workflows: ["measurement-files-workflow", "analysis-campaign-workflow"],
    };

    it("offers the document, the Data Lab, later files, another campaign and the table", () => {
        expect(links("d 1", urls).map((l) => [l.key, l.href])).toEqual([
            ["document", "/en/report/d 1"],
            ["curves", "/en/discover?doc=d%201"],
            ["files", "/en/plugins/measurement-files-workflow?document=d%201"],
            ["again", "/en/plugins/analysis-campaign-workflow"],
            ["csv", urls.csv],
        ]);
    });

    it("offers later files and another campaign only when the server lists their workflow", () => {
        const keys = (workflows) =>
            links("d1", { ...urls, workflows }).map((l) => l.key);
        expect(keys([])).toEqual(["document", "curves", "csv"]);
        expect(keys(["analysis-campaign-workflow"])).not.toContain("files");
        expect(keys(["measurement-files-workflow"])).not.toContain("again");
        expect(
            links(null, { ...urls, workflows: undefined }).map((l) => l.key),
        ).toEqual(["csv"]);
    });

    it("adds the interpretations only when the server lists that workflow", () => {
        const keys = (extra) =>
            links("d1", { ...urls, ...extra }).map((l) => l.key);
        expect(keys({})).not.toContain("interpretations");
        expect(
            keys({ workflows: ["analysis-campaign-workflow"] }),
        ).not.toContain("interpretations");
        const found = links("d 1", {
            ...urls,
            workflows: ["interpretations-workflow"],
        }).find((l) => l.key === "interpretations");
        expect(found.href).toBe(
            "/en/plugins/interpretations-workflow?document=d%201",
        );
        expect(found.external).toBe(false);
    });

    it("keeps the campaign and the table without a document, and drops the table without a url", () => {
        expect(links(null, urls).map((l) => l.key)).toEqual(["again", "csv"]);
        expect(links(null, { ...urls, csv: null }).map((l) => l.key)).toEqual([
            "again",
        ]);
    });

    it("marks the table as a download and the pages as new tabs", () => {
        const found = Object.fromEntries(
            links("d1", urls).map((l) => [l.key, l]),
        );
        expect(found.csv.download).toBe(true);
        expect(found.document.external).toBe(true);
        expect(found.again.external).toBe(false);
    });
});

describe("resourceLinks", () => {
    const urls = { resourceReport: "/en/report/" };

    it("groups the created components and samples with their report links", () => {
        const groups = resourceLinks(
            [
                ...REPORT.resources,
                made("component", "c2", "created", "r2", ""),
                made("component", "c3", "completed"),
            ],
            urls,
        );
        expect(groups.map((g) => [g.model, g.title])).toEqual([
            ["component", "2 components"],
            ["sample", "1 sample"],
        ]);
        expect(groups[0].items).toEqual([
            { id: "c1", label: "Folio 12r", href: "/en/report/c1" },
            { id: "c2", label: "Component", href: "/en/report/c2" },
        ]);
        expect(groups[1].items[0].label).toBe("Sample");
    });

    it("drops a group with nothing created", () => {
        expect(resourceLinks([made("analysis", "a1")], urls)).toEqual([]);
        expect(resourceLinks(undefined, urls)).toEqual([]);
    });
});

describe("phaseNote", () => {
    it("sends a run not written yet to the step that moves it", () => {
        expect(phaseNote({ state: "writing" })).toMatchObject({
            step: "create",
            stepLabel: "Go to « Review and create »",
            text: "The campaign is still being created. Return to the « Review and create » step to follow its progress.",
        });
        expect(phaseNote({ state: "review" })).toMatchObject({
            step: "create",
        });
        expect(phaseNote({ state: "collecting" })).toMatchObject({
            step: "data",
            stepLabel: "Go to « Data »",
        });
    });

    it("closes a campaign being deleted or deleted, or gone, with no step", () => {
        expect(phaseNote({ state: "undoing" })).toEqual({
            step: null,
            text: "This campaign is being deleted.",
        });
        expect(phaseNote({ state: "undone" })).toEqual({
            step: null,
            text: "This campaign has been deleted.",
        });
        expect(phaseNote(new (class extends Error {})())).toBeNull();
    });

    it("says nothing for a written run", () => {
        expect(phaseNote(WRITTEN)).toBeNull();
    });
});

describe("undoneView", () => {
    it("lists what was removed and what was kept", () => {
        const view = undoneView({
            removed: { analyses: 2, samples: 0, components: 1 },
            kept: [
                {
                    name: "Folio 12r",
                    label: "Component",
                    reason: "kept_linked",
                },
            ],
            failed: 0,
        });
        expect(view).toEqual({
            warning: true,
            lines: [
                "2 analyses removed",
                "1 component removed",
                "1 item kept: Folio 12r (Component)",
            ],
        });
    });

    it("flags a failure and is quiet when nothing was kept", () => {
        expect(
            undoneView({ removed: { analyses: 1 }, kept: [], failed: 2 }),
        ).toEqual({
            warning: true,
            lines: ["1 analysis removed", "2 additions could not be removed"],
        });
        expect(
            undoneView({ removed: { analyses: 1 }, kept: [], failed: 0 }),
        ).toEqual({
            warning: false,
            lines: ["1 analysis removed"],
        });
        expect(undoneView(null)).toEqual({ warning: false, lines: [] });
    });
});

describe("deleteNotes", () => {
    it("says what « Delete » removes", () => {
        expect(deleteNotes(REPORT)).toEqual([
            "« Delete » removes what this campaign created and nobody has modified since: 3 analyses, 1 sample, 1 component. Anything modified since is kept and listed.",
        ]);
    });
});

describe("images in the summary", () => {
    const byKey = (list) => Object.fromEntries(list.map((m) => [m.key, m]));

    it("adds the manifests and images the report counts, only when some", () => {
        expect(byKey(metrics(REPORT)).images).toBeUndefined();
        const found = byKey(metrics({ ...REPORT, manifests: 2, images: 14 }));
        expect(found.manifests.value).toBe(2);
        expect(found.manifests.label).toBe("image manifests created");
        expect(found.images.value).toBe(14);
        expect(found.images.label).toBe("images published");
    });

    it("says what « Delete » does to the published images", () => {
        const notes = deleteNotes({ ...REPORT, manifests: 2, images: 14 });
        expect(notes).toHaveLength(2);
        expect(notes[1]).toContain("images");
        expect(notes[1]).toContain("is kept");
        expect(deleteNotes(REPORT)).toHaveLength(1);
    });
});

describe("draftsBreakdown", () => {
    it("counts the records the campaign created, by model", () => {
        const found = (model, action = "created") => ({ model, action });
        expect(
            draftsBreakdown([
                ...Array.from({ length: 6 }, () => found("analysis")),
                found("sample"),
                found("sample"),
                found("component", "existing"),
            ]),
        ).toBe("6 analyses, 2 samples");
        expect(draftsBreakdown([found("analysis")])).toBe("1 analysis");
        expect(draftsBreakdown([])).toBe("");
    });
});
