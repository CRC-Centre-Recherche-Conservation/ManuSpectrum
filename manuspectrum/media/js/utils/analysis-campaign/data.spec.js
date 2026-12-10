import { describe, expect, it } from "vitest";

import {
    buildFailure,
    canDownloadTable,
    closedNote,
    dataValue,
    exportLine,
    readButton,
    readingLine,
    readingProgress,
    receivedLine,
    stepLink,
    stepView,
} from "./data";

const run = (state, extra = {}) => ({
    id: "r1",
    state,
    counts: { total: 0 },
    rowTotals: { total: 0, ready: 0 },
    build_failed: "",
    build_failed_label: null,
    ...extra,
});

describe("stepView", () => {
    it.each([
        [run("collecting"), "empty"],
        [run("collecting", { counts: { total: 3 } }), "received"],
        [run("preparing", { counts: { total: 3 } }), "reading"],
        [run("review", { counts: { total: 3 } }), "nothing"],
        [run("review", { rowTotals: { total: 2, ready: 1 } }), "read"],
        [run("writing"), "closed"],
        [run("written"), "closed"],
        [run("undoing"), "closed"],
        [run("undone"), "gone"],
        [null, "gone"],
    ])("%j is %s", (state, expected) => {
        expect(stepView(state)).toBe(expected);
    });
});

describe("what the step says of the run", () => {
    it("names the state of a run the step can no longer change", () => {
        expect(closedNote("writing")).toBe(
            "The campaign is being created: this step can no longer change.",
        );
        expect(closedNote("written")).toBe(
            "The campaign has been created: this step can no longer change.",
        );
        expect(closedNote("undoing")).toBe(
            "The campaign is being removed: this step can no longer change.",
        );
        expect(closedNote("undone")).toBe("This campaign has been removed.");
        expect(closedNote("review")).toBe("");
        expect(closedNote("collecting")).toBe("");
    });

    it("sends a closed step to the step that shows the run", () => {
        expect(stepLink("writing").step).toBe("create");
        expect(stepLink("written").step).toBe("create");
        expect(stepLink("undoing").step).toBe("create");
        expect(stepLink("undone").step).toBe("document");
        expect(stepLink("gone").step).toBe("document");
        expect(stepLink("review")).toBeNull();
        expect(stepLink("writing").text).toBe("Go to « Check and create »");
        expect(stepLink("gone").text).toBe("Go to « Document »");
    });

    it("counts the files received and the files being read", () => {
        expect(receivedLine(run("collecting", { counts: { total: 1 } }))).toBe(
            "1 file received",
        );
        expect(receivedLine(run("collecting", { counts: { total: 5 } }))).toBe(
            "5 files received",
        );
        expect(readingLine(run("preparing", { counts: { total: 5 } }))).toBe(
            "Reading 5 files on the server…",
        );
    });

    it("counts the files read against the files to read", () => {
        const progress = { queued: 1, claimed: 1, prepared: 2, failed: 1 };
        expect(
            readingProgress(
                run("preparing", { progress: { ...progress, total: 5 } }),
            ),
        ).toEqual({ text: "Reading: 3 / 5 files", percent: 60 });
        expect(
            readingProgress(
                run("preparing", {
                    progress: { prepared: 0, total: 1 },
                }),
            ).text,
        ).toBe("Reading: 0 / 1 file");
    });

    it("has no progress for a run that carries none or none to count", () => {
        expect(readingProgress(run("preparing"))).toBeNull();
        expect(readingProgress(run("review", { progress: null }))).toBeNull();
        expect(
            readingProgress(run("preparing", { progress: { total: 0 } })),
        ).toBeNull();
        expect(readingProgress(null)).toBeNull();
    });

    it("words a reading that failed with the server's sentence, or its own", () => {
        expect(buildFailure(run("review"))).toBe("");
        expect(
            buildFailure(
                run("review", {
                    build_failed: "time_limit",
                    build_failed_label: "Too long.",
                }),
            ),
        ).toBe("Too long.");
        expect(
            buildFailure(run("review", { build_failed: "unexpected" })),
        ).toBe("The reading failed: read the files again.");
    });
});

describe("readButton", () => {
    it("reads the files once some are received", () => {
        expect(readButton(run("collecting"), 0)).toBeNull();
        expect(
            readButton(run("collecting", { counts: { total: 2 } }), 0),
        ).toEqual({ text: "Read the files" });
    });

    it("reads the new files of a run in review, or the files again after a failure", () => {
        const review = run("review", {
            counts: { total: 14 },
            rowTotals: { total: 3, ready: 3 },
        });
        expect(readButton(review, 14)).toBeNull();
        expect(readButton(review, 10)).toEqual({ text: "Read the new files" });
        expect(
            readButton({ ...review, build_failed: "unexpected" }, 14),
        ).toEqual({ text: "Read the files again" });
        expect(
            readButton(run("writing", { counts: { total: 2 } }), 0),
        ).toBeNull();
        expect(readButton(run("preparing"), 0)).toBeNull();
    });
});

describe("dataValue", () => {
    it("keeps the run, the files read and the rows built", () => {
        expect(dataValue(run("review", { counts: { total: 14 } }), 3)).toEqual({
            run_id: "r1",
            files: 14,
            rows: 3,
        });
    });
});

describe("exportLine", () => {
    it("counts the positions the export gave and those that name a page", () => {
        expect(exportLine({ export: { zones: 3, matched: 3 } })).toBe(
            "3 positions in the export",
        );
        expect(exportLine({ export: { zones: 1, matched: 1 } })).toBe(
            "1 position in the export",
        );
        expect(exportLine({ export: { zones: 4, matched: 2 } })).toBe(
            "4 positions in the export, 2 on a page of this document",
        );
    });

    it("says nothing without a position or without the answer", () => {
        expect(exportLine({ export: { zones: 0, matched: 0 } })).toBeNull();
        expect(exportLine({})).toBeNull();
        expect(exportLine(null)).toBeNull();
    });
});

describe("canDownloadTable", () => {
    const withFile = { id: "w1", files: [{ nature: "measure" }] };
    const noFile = { id: "w2", files: [] };

    it("is true in review when a row holds a file", () => {
        expect(canDownloadTable(run("review"), [noFile, withFile])).toBe(true);
    });

    it("does not count the files of imaging rows", () => {
        const imaging = {
            id: "w4",
            kind: "imaging",
            files: [{ nature: "image" }],
        };
        expect(canDownloadTable(run("review"), [imaging])).toBe(false);
        expect(canDownloadTable(run("review"), [imaging, withFile])).toBe(true);
    });

    it("is false without a row holding a file, or without rows", () => {
        expect(canDownloadTable(run("review"), [noFile])).toBe(false);
        expect(canDownloadTable(run("review"), [{ id: "w3" }])).toBe(false);
        expect(canDownloadTable(run("review"), [])).toBe(false);
        expect(canDownloadTable(run("review"), null)).toBe(false);
    });

    it("is false when the run can no longer change", () => {
        expect(canDownloadTable(run("written"), [withFile])).toBe(false);
        expect(canDownloadTable(run("preparing"), [withFile])).toBe(false);
        expect(canDownloadTable(null, [withFile])).toBe(false);
    });
});
