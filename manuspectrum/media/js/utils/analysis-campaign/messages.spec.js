import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import { ApiError } from "../measurement-files/api";
import { deleteBatch } from "../measurement-files/delete-batch";
import {
    campaignErrorText,
    campaignRead,
    createdCounts,
    deleteWarning,
    undoReportLines,
} from "./messages";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

const made = (model, action = "created") => ({ model, action, id: model });

describe("createdCounts", () => {
    it("counts the resources the campaign created, by model", () => {
        expect(
            createdCounts([
                made("analysis"),
                made("analysis"),
                made("sample"),
                made("component"),
                made("component"),
                made("component"),
                made("analysis", "completed"),
            ]),
        ).toEqual({ analyses: 2, samples: 1, components: 3 });
    });

    it("is zero for nothing", () => {
        expect(createdCounts(undefined)).toEqual({
            analyses: 0,
            samples: 0,
            components: 0,
        });
    });
});

describe("deleteWarning of a deleted campaign", () => {
    it("says it is already deleted and what « Delete » then does", () => {
        expect(deleteWarning({ state: "undone" })).toBe(
            "This campaign is already deleted: « Delete » removes it from your unfinished workflows.",
        );
    });
});

describe("deleteWarning", () => {
    it("says nothing is written before the first row is written", () => {
        for (const run of [
            { state: "collecting" },
            { state: "review", rows: { ready: 4 } },
            undefined,
        ]) {
            expect(deleteWarning(run)).toBe(
                "Nothing has been recorded yet: « Delete » abandons this campaign and empties its upload area.",
            );
        }
    });

    it("names what a written campaign created", () => {
        const run = {
            state: "written",
            rows: { written: 3 },
            created: { analyses: 3, samples: 1, components: 2 },
        };
        expect(deleteWarning(run)).toBe(
            "« Delete » removes what this campaign created and nobody has modified since: 3 analyses, 1 sample, 2 components. Anything modified since is kept and listed.",
        );
    });

    it("reads the singular and the catalogue", () => {
        mocked.default.activeLanguage = "fr";
        mocked.default.translations = {
            acDeleteWritten: "retire {analyses} / {samples} / {components}",
            mfAnalysesOne: "{n} analyse",
            acSamplesOne: "{n} échantillon",
            acComponentsOne: "{n} composant",
        };
        expect(
            deleteWarning({
                state: "written",
                rows: { written: 1 },
                created: { analyses: 0, samples: 1, components: 0 },
            }),
        ).toBe("retire 0 analyse / 1 échantillon / 0 composant");
    });

    it("counts the written rows of a stopped campaign whose resources are not listed", () => {
        expect(
            deleteWarning({ state: "review", rows: { written: 2, ready: 5 } }),
        ).toBe(
            "« Delete » removes what this campaign created and nobody has modified since: 2 analyses recorded so far, with their samples and components. Anything modified since is kept and listed.",
        );
    });
});

describe("undoReportLines", () => {
    it("has one line per non-zero count and names what was kept", () => {
        const lines = undoReportLines({
            removed: {
                analyses: 3,
                samples: 1,
                components: 0,
                tiles: 2,
                fills: 1,
                files: 4,
            },
            kept: [
                {
                    kind: "resource",
                    name: "Analysis A",
                    label: "Changed since: kept.",
                },
                { kind: "tile", name: "", label: "Published since: kept." },
            ],
            failed: 1,
        });
        expect(lines).toEqual([
            "3 analyses removed",
            "1 sample removed",
            "3 additions to existing records removed",
            "4 files removed",
            "2 items kept: Analysis A (Changed since: kept.), Published since: kept.",
            "1 addition could not be removed",
        ]);
    });

    it("is empty for an empty report", () => {
        expect(undoReportLines({ removed: {}, kept: [], failed: 0 })).toEqual(
            [],
        );
        expect(undoReportLines({})).toEqual([]);
    });
});

const answerOf = (report) => ({ state: "undone", report });

describe("campaignRead.progress", () => {
    it("counts the rows the undo has dealt with, removed or kept", () => {
        expect(
            campaignRead.progress({
                rows: { written: 2, undone: 5, kept: 1, failed: 1 },
            }),
        ).toEqual({ done: 6, total: 8, percent: 75 });
    });

    it("is null without rows to undo", () => {
        expect(campaignRead.progress({ rows: {} })).toBeNull();
        expect(campaignRead.progress(null)).toBeNull();
    });
});

describe("campaignRead", () => {
    const fakeApi = (overrides = {}) => ({
        run: vi.fn(async () => ({ state: "review", rows: { written: 0 } })),
        report: vi.fn(async () =>
            answerOf({ removed: {}, kept: [], failed: 0 }),
        ),
        ...overrides,
    });

    it("hands a written run the counts of its report", async () => {
        const api = fakeApi({
            run: vi.fn(async () => ({
                state: "written",
                rows: { written: 1 },
            })),
            report: vi.fn(async () => ({
                state: "written",
                report: { resources: [made("analysis"), made("sample")] },
            })),
        });
        const run = await campaignRead.run(api, "r1");
        expect(run.created).toEqual({ analyses: 1, samples: 1, components: 0 });
        expect(api.report).toHaveBeenCalledWith("r1");
    });

    it("does not ask for the report of a run that is not written", async () => {
        const api = fakeApi();
        await campaignRead.run(api, "r1");
        expect(api.report).not.toHaveBeenCalled();
    });

    it("keeps the run when the report cannot be read, and lets a vanished run through", async () => {
        const written = { state: "written", rows: { written: 1 } };
        const api = fakeApi({
            run: vi.fn(async () => written),
            report: vi.fn(async () => {
                throw new ApiError(409, "busy");
            }),
        });
        expect(await campaignRead.run(api, "r1")).toEqual(written);
        api.run = vi.fn(async () => {
            throw new ApiError(404, "gone");
        });
        await expect(campaignRead.run(api, "r1")).rejects.toMatchObject({
            reason: "gone",
        });
    });

    it("reads the report while undoing or undone, and none before", async () => {
        const report = { removed: { analyses: 1 }, kept: [], failed: 0 };
        const api = fakeApi({ report: vi.fn(async () => answerOf(report)) });
        expect(await campaignRead.report(api, "r1", { state: "undoing" })).toBe(
            report,
        );
        expect(await campaignRead.report(api, "r1", { state: "undone" })).toBe(
            report,
        );
        api.report.mockClear();
        expect(await campaignRead.report(api, "r1", { state: "review" })).toBe(
            null,
        );
        expect(api.report).not.toHaveBeenCalled();
    });

    it("takes a report that is not ready for none and throws the other failures", async () => {
        const api = fakeApi({
            report: vi.fn(async () => {
                throw new ApiError(409, "busy");
            }),
        });
        expect(await campaignRead.report(api, "r1", { state: "undoing" })).toBe(
            null,
        );
        api.report = vi.fn(async () => {
            throw new ApiError(404, "gone");
        });
        await expect(
            campaignRead.report(api, "r1", { state: "undoing" }),
        ).rejects.toMatchObject({ reason: "gone" });
    });

    it("shows lines only when something was kept, and flags failures", () => {
        expect(
            campaignRead.lines({
                removed: { analyses: 2 },
                kept: [],
                failed: 0,
            }),
        ).toEqual([]);
        expect(campaignRead.lines(null)).toEqual([]);
        expect(
            campaignRead.lines({
                removed: {},
                kept: [{ kind: "tile", name: "A", label: "x" }],
                failed: 0,
            }),
        ).toHaveLength(1);
        expect(campaignRead.failed({ failed: 2 })).toBe(true);
        expect(campaignRead.failed({ failed: 0 })).toBe(false);
        expect(campaignRead.failed(null)).toBe(false);
    });

    it("drives the shared delete sequence from a written run to the history", async () => {
        const report = {
            removed: { analyses: 1 },
            kept: [{ kind: "tile", name: "A", label: "Changed since: kept." }],
            failed: 0,
        };
        const api = {
            run: vi.fn(async () => ({
                state: "written",
                rows: { written: 1 },
            })),
            report: vi.fn(async (id) => ({
                state: "undone",
                report: id === "r1" && report,
            })),
            undo: vi.fn(async () => ({ state: "undone" })),
            forgetWorkflow: vi.fn(async () => {}),
        };
        const confirm = vi.fn(async () => true);
        const onReport = vi.fn(async () => {});
        const outcome = await deleteBatch({
            api,
            runId: "r1",
            confirm,
            onReport,
            read: campaignRead,
        });
        expect(outcome).toEqual({ leave: true });
        expect(confirm.mock.calls[0][0]).toContain("« Delete » removes what");
        expect(onReport).toHaveBeenCalledWith([
            "1 analysis removed",
            "1 item kept: A (Changed since: kept.)",
        ]);
        expect(api.forgetWorkflow).toHaveBeenCalledWith("r1");
    });
});

describe("leaving a campaign with nothing written", () => {
    const ZERO = {
        removed: {
            analyses: 0,
            samples: 0,
            components: 0,
            tiles: 0,
            fills: 0,
            files: 0,
        },
        kept: [],
        failed: 0,
    };

    it.each([
        ["collecting", { state: "collecting", rows: {} }],
        ["review", { state: "review", rows: { ready: 4, draft: 1 } }],
    ])(
        "asks the right question, undoes once, shows no report and leaves from %s",
        async (_state, run) => {
            const api = {
                run: vi.fn(async () => run),
                undo: vi.fn(async () => ({ state: "undone" })),
                report: vi.fn(async () => ({ state: "undone", report: ZERO })),
                forgetWorkflow: vi.fn(async () => {}),
            };
            const confirm = vi.fn(async () => true);
            const onReport = vi.fn(async () => {});
            const sleep = vi.fn(async () => {});
            const outcome = await deleteBatch({
                api,
                runId: "r1",
                confirm,
                onReport,
                sleep,
                read: campaignRead,
            });
            expect(outcome).toEqual({ leave: true });
            expect(confirm).toHaveBeenCalledTimes(1);
            expect(confirm.mock.calls[0][0]).toBe(
                "Nothing has been recorded yet: « Delete » abandons this campaign and empties its upload area.",
            );
            expect(confirm.mock.calls[0][0]).not.toMatch(
                /removes|analys|sample|component/,
            );
            expect(api.undo).toHaveBeenCalledTimes(1);
            expect(sleep).not.toHaveBeenCalled();
            expect(onReport).not.toHaveBeenCalled();
            expect(api.forgetWorkflow).toHaveBeenCalledWith("r1");
        },
    );

    it.each([
        ["writing", { state: "writing", rows: { ready: 1 } }],
        ["preparing", { state: "preparing", rows: {} }],
    ])(
        "still refuses a campaign that is %s, without asking",
        async (_s, run) => {
            const api = {
                run: vi.fn(async () => run),
                undo: vi.fn(),
                forgetWorkflow: vi.fn(),
            };
            const confirm = vi.fn(async () => true);
            const outcome = await deleteBatch({
                api,
                runId: "r1",
                confirm,
                read: campaignRead,
            });
            expect(outcome.leave).toBe(false);
            expect(outcome.message).toBeTruthy();
            expect(confirm).not.toHaveBeenCalled();
            expect(api.undo).not.toHaveBeenCalled();
            expect(api.forgetWorkflow).not.toHaveBeenCalled();
        },
    );
});

describe("undoReportLines and manifests", () => {
    it("counts the manifests removed", () => {
        expect(
            undoReportLines({
                removed: { analyses: 1, manifests: 2 },
                kept: [],
                failed: 0,
            }),
        ).toEqual(["1 analysis removed", "2 image manifests removed"]);
        expect(
            undoReportLines({ removed: { manifests: 1 }, kept: [] }),
        ).toEqual(["1 image manifest removed"]);
    });

    it("names the analysis whose images were kept, and why", () => {
        const lines = undoReportLines({
            removed: {},
            kept: [
                {
                    kind: "manifest",
                    name: "XRF map",
                    label: "A view carries an annotation.",
                },
                { kind: "manifest", name: "", label: "Someone changed it." },
            ],
        });
        expect(lines).toEqual([
            "2 items kept: Images of XRF map (A view carries an annotation.), Images (Someone changed it.)",
        ]);
    });
});

describe("campaignRead.texts", () => {
    const { texts } = campaignRead;

    it("words every sentence of the delete sequence for a campaign", () => {
        const all = [
            texts.gone(),
            texts.noBatch(),
            texts.busy("writing"),
            texts.busy("preparing"),
            texts.undoing(),
            texts.undoingProgress({ done: 4, total: 9, percent: 44 }),
            texts.undoSlow(),
            texts.undoFailed(),
            texts.error({ reason: "gone" }),
        ];
        for (const text of all) expect(text).not.toMatch(/batch|lot/i);
        expect(texts.gone()).toBe(
            "This campaign no longer exists on the server (deleted after 30 days without activity, or from another tab). Only this workflow will be deleted.",
        );
        expect(texts.undoing()).toBe("Removing what this campaign created…");
        expect(texts.undoingProgress({ done: 4, total: 9, percent: 44 })).toBe(
            "Removing what this campaign created… 4 / 9 (44 %)",
        );
        expect(texts.undoFailed()).toBe(
            "Some items could not be removed. The campaign is kept: use « Delete » again to retry.",
        );
        expect(texts.undoSlow()).toBe(
            "The removal is taking longer than expected. The campaign is kept: use « Delete » again later to check it.",
        );
    });

    it("keeps the server's own words for any other refusal", () => {
        expect(campaignErrorText("network")).toBe(
            "The server could not be reached.",
        );
        expect(campaignErrorText("gone")).toBe(
            "This campaign no longer exists on the server.",
        );
    });
});
