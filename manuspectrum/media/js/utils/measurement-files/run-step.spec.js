import { describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    badgeOf,
    blockedNotice,
    clockText,
    executeLabel,
    failureLine,
    isResume,
    progressView,
    railText,
    recapMetrics,
    recentView,
    runValue,
    startedAtOf,
    statusTitle,
    stoppedNote,
    allWritten,
    canRetry,
    formatLines,
    isBusy,
    showProgress,
    showRun,
} from "./run-step";

const summary = {
    planned: { raw_files: 3, csv_files: 4, tiles: 7, analyses: 2 },
    review: { ready: 4, to_decide: 0, no_analysis: 1, aside: 2 },
};

describe("history value", () => {
    it("keeps the run id and the client's start time", () => {
        expect(runValue("r1", "2026-11-29T10:00:00.000Z")).toEqual({
            run_id: "r1",
            started_at: "2026-11-29T10:00:00.000Z",
        });
        expect(runValue("r1")).toEqual({ run_id: "r1", started_at: null });
    });

    it("reads the start time back, null when there is none", () => {
        expect(startedAtOf({ run_id: "r1", started_at: "x" })).toBe("x");
        expect(startedAtOf({ run_id: "r1" })).toBeNull();
        expect(startedAtOf(null)).toBeNull();
    });
});

describe("recapMetrics", () => {
    it("reads the planned counts and the files left out", () => {
        const metrics = recapMetrics(summary);
        expect(metrics.map((m) => [m.key, m.value])).toEqual([
            ["raw", 3],
            ["csv", 4],
            ["tiles", 7],
            ["analyses", 2],
            ["aside", 3],
        ]);
        expect(metrics.find((m) => m.key === "analyses").label).toBe(
            "analyses updated",
        );
    });

    it("tones the files left out as neutral: nothing has failed before the write", () => {
        expect(recapMetrics(summary).find((m) => m.key === "aside").tone).toBe(
            "plain",
        );
    });

    it("counts zero for a summary without numbers", () => {
        expect(recapMetrics({}).every((m) => m.value === 0)).toBe(true);
    });
});

describe("railText", () => {
    it("counts tiles and analyses with their plurals", () => {
        expect(railText({ tiles: 1, analyses: 1 })).toBe(
            "1 file entry to attach on 1 analysis",
        );
        expect(railText({ tiles: 290, analyses: 145 })).toBe(
            "290 file entries to attach on 145 analyses",
        );
        expect(railText({})).toBe("0 file entries to attach on 0 analyses");
    });
});

describe("blockedNotice", () => {
    it("names the files pending decision and sends back to the review", () => {
        const notice = blockedNotice({ ok: false, reason: "pending", n: 2 });
        expect(notice.step).toBe("review");
        expect(notice.text).toContain("2 files");
        expect(
            blockedNotice({ ok: false, reason: "pending", n: 1 }).text,
        ).toContain("1 file ");
    });

    it("says there is nothing to write", () => {
        const notice = blockedNotice({ ok: false, reason: "nothing" });
        expect(notice.step).toBe("review");
        expect(notice.text).toContain("Nothing to attach");
    });

    it("has no notice when the run may start or is past the review", () => {
        expect(blockedNotice({ ok: true })).toBeNull();
        expect(blockedNotice({ ok: false, reason: "phase" })).toBeNull();
    });
});

describe("progress", () => {
    it("writes tiles and the percentage", () => {
        const view = progressView({ done: 3, total: 8, percent: 37 });
        expect(view.line).toBe("3 / 8 file entries");
        expect(view.percent).toBe("37%");
        expect(view.width).toBe("37%");
    });

    it("uses the singular for one tile", () => {
        expect(progressView({ done: 0, total: 1, percent: 0 }).line).toBe(
            "0 / 1 file entry",
        );
    });

    it("says how many were written and how many failed, only when some failed", () => {
        expect(failureLine({ done: 5, failed: 2 })).toBe(
            "5 attached · 2 failed",
        );
        expect(failureLine({ done: 5, failed: 0 })).toBe("");
    });

    it("notes a run that stopped short without failures", () => {
        expect(stoppedNote({ done: 3, total: 8, failed: 0 })).toContain(
            "3 of 8",
        );
        expect(stoppedNote({ done: 8, total: 8, failed: 0 })).toBe("");
        expect(
            stoppedNote({ done: 3, total: 8, failed: 0 }, [
                "acStoppedNote",
                "Stopped: {done} of {total} rows",
            ]),
        ).toBe("Stopped: 3 of 8 rows");
        expect(stoppedNote({ done: 3, total: 8, failed: 1 })).toBe("");
    });
});

describe("clockText", () => {
    it("counts from the start, nothing without one", () => {
        const start = "2026-11-29T10:00:00.000Z";
        expect(clockText(start, Date.parse(start) + 65000)).toBe("01:05");
        expect(clockText(null, Date.now())).toBe("");
    });
});

describe("statusTitle", () => {
    it("tells writing, stopping and done apart", () => {
        expect(statusTitle({ phase: "writing", stopRequested: false })).toBe(
            "Attaching the files…",
        );
        expect(statusTitle({ phase: "writing", stopRequested: true })).toBe(
            "Stopping after the current analysis…",
        );
        expect(statusTitle({ phase: "written", stopRequested: false })).toBe(
            "Import completed",
        );
    });
});

describe("badges and recent files", () => {
    it("maps an item state to a badge", () => {
        expect(badgeOf("written")).toMatchObject({
            kind: "written",
            label: "Attached",
        });
        expect(badgeOf("claimed")).toMatchObject({
            kind: "running",
            label: "In progress",
        });
        expect(badgeOf("failed")).toMatchObject({
            kind: "failed",
            label: "Error",
        });
        expect(badgeOf("prepared")).toMatchObject({
            kind: "pending",
            label: "Waiting",
        });
    });

    it("lists the files in progress with the reason of a failure", () => {
        const rows = recentView([
            { id: "1", name: "a.asd", state: "written", error_label: "" },
            {
                id: "2",
                name: "b.asd",
                state: "failed",
                error_label: "Unreadable",
            },
            { id: "3", name: "c.asd", state: "queued", error_label: "" },
            { id: "4", name: "d.asd", state: "removed", error_label: "" },
        ]);
        expect(rows.map((r) => r.name)).toEqual(["a.asd", "b.asd"]);
        expect(rows[1].detail).toBe("Unreadable");
        expect(rows[0].detail).toBe("");
    });
});

describe("resuming a stopped run", () => {
    it("is a run back in review that already holds written tiles", () => {
        expect(isResume("review", { done: 3, total: 8 })).toBe(true);
        expect(isResume("review", { done: 0, total: 8 })).toBe(false);
        expect(isResume("written", { done: 3, total: 8 })).toBe(false);
    });

    it("labels the button for the rest", () => {
        expect(executeLabel(true)).toBe("Import the remaining files");
        expect(executeLabel(false)).toBe("Start the import");
    });
});

describe("phase rules", () => {
    it("follows a run while the server works on it", () => {
        for (const phase of ["writing", "undoing", "preparing"]) {
            expect(isBusy(phase)).toBe(true);
        }
        for (const phase of ["review", "written", "undone", "gone"]) {
            expect(isBusy(phase)).toBe(false);
        }
    });

    it("shows the recap in review and the progress while writing or written", () => {
        expect(showRun("review")).toBe(true);
        expect(showRun("written")).toBe(false);
        expect(showProgress("writing")).toBe(true);
        expect(showProgress("written")).toBe(true);
        expect(showProgress("review")).toBe(false);
    });

    it("offers a retry only when something failed, in review or written", () => {
        const failed = { failed: 1, done: 3, total: 4 };
        const clean = { failed: 0, done: 4, total: 4 };
        expect(canRetry("written", failed)).toBe(true);
        expect(canRetry("review", failed)).toBe(true);
        expect(canRetry("writing", failed)).toBe(false);
        expect(canRetry("undone", failed)).toBe(false);
        expect(canRetry("written", clean)).toBe(false);
    });

    it("calls the batch written only when every tile is there and none failed", () => {
        expect(allWritten("written", { failed: 0, done: 4, total: 4 })).toBe(
            true,
        );
        expect(allWritten("written", { failed: 1, done: 4, total: 4 })).toBe(
            false,
        );
        expect(allWritten("written", { failed: 0, done: 3, total: 4 })).toBe(
            false,
        );
        expect(allWritten("written", { failed: 0, done: 0, total: 0 })).toBe(
            false,
        );
        expect(allWritten("review", { failed: 0, done: 4, total: 4 })).toBe(
            false,
        );
    });
});

describe("formatLines", () => {
    it("names a known format by its product and keeps an unknown one as is", () => {
        expect(
            formatLines([
                ["asd", 2],
                ["zzz", 1],
            ]),
        ).toEqual([
            { label: "ASD (FieldSpec)", count: 2 },
            { label: "zzz", count: 1 },
        ]);
    });
});
