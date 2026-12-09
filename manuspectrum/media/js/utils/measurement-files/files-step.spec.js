import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    createUnloadGuard,
    filesValue,
    isReadOnly,
    readable,
    readCount,
    refusalGroups,
    storedGroups,
    toggleSource,
    sendLine,
    zipLine,
    stepState,
    foldersOf,
    folderState,
    refusalSummary,
    sendAnnouncement,
    mergeRefusals,
    limitsLine,
    sourcesFor,
    storedTotals,
    uploadPercent,
} from "./files-step";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

describe("toggleSource", () => {
    it("turns one side off and on again", () => {
        expect(toggleSource({ a: true, b: true }, "a")).toEqual({
            a: false,
            b: true,
        });
        expect(toggleSource({ a: false, b: true }, "a")).toEqual({
            a: true,
            b: true,
        });
    });

    it("keeps at least one side on", () => {
        expect(toggleSource({ a: false, b: true }, "b")).toEqual({
            a: false,
            b: true,
        });
    });
});

describe("refusalGroups", () => {
    it("groups by reason, type_not_allowed first, then the largest", () => {
        const kind = "This file type is not accepted.";
        const groups = refusalGroups([
            { name: "a.csv", reason: "duplicate", label: "Already here." },
            { name: "b.pdf", reason: "type_not_allowed", label: kind },
            { name: "c.csv", reason: "duplicate", label: "Already here." },
            { name: "d.xlsx", reason: "type_not_allowed", label: kind },
            { name: "e.bin", reason: "too_large", label: "Too large." },
        ]);
        expect(groups.map((g) => g.reason)).toEqual([
            "type_not_allowed",
            "duplicate",
            "too_large",
        ]);
        expect(groups[0]).toMatchObject({
            text: "This file type is not accepted.",
            names: ["b.pdf", "d.xlsx"],
            count: 2,
        });
    });

    it("takes the server label as the text of a group", () => {
        const [group] = refusalGroups([
            { name: "a.pdf", reason: "type_not_allowed", label: "Refusé." },
        ]);
        expect(group.text).toBe("Refusé.");
    });

    it("lists the first names only and counts the rest", () => {
        const rows = Array.from({ length: 8 }, (_, i) => ({
            name: `f${i}.pdf`,
            reason: "type_not_allowed",
        }));
        const [group] = refusalGroups(rows, { shown: 5 });
        expect(group.shown).toHaveLength(5);
        expect(group.more).toBe(3);
        expect(group.count).toBe(8);
    });

    it("is empty without a refusal", () => {
        expect(refusalGroups([])).toEqual([]);
    });
});

describe("sendLine and zipLine", () => {
    it("reads sent / n files and the package in progress", () => {
        expect(
            sendLine({
                sentFiles: 64,
                totalFiles: 150,
                chunksDone: 1,
                chunks: 3,
            }),
        ).toBe("Sending: 64 / 150 files · package 2 / 3");
    });

    it("never names a package past the last", () => {
        expect(
            sendLine({ sentFiles: 3, totalFiles: 3, chunksDone: 3, chunks: 3 }),
        ).toBe("Sending: 3 / 3 files · package 3 / 3");
    });

    it("uses the singular for one file and for one ZIP member", () => {
        expect(
            sendLine({ sentFiles: 0, totalFiles: 1, chunksDone: 0, chunks: 1 }),
        ).toBe("Sending: 0 / 1 file · package 1 / 1");
        expect(zipLine(1)).toBe("ZIP · 1 file extracted");
        expect(zipLine(150)).toBe("ZIP · 150 files extracted");
    });
});

describe("sendAnnouncement", () => {
    const at = (sent) => ({ sentFiles: sent, totalFiles: 100 });

    it("changes only at the start, each 25 % and the end", () => {
        expect(sendAnnouncement(null)).toBe("");
        expect(sendAnnouncement(at(0))).toBe("Sending: 0 percent");
        expect(sendAnnouncement(at(24))).toBe("Sending: 0 percent");
        expect(sendAnnouncement(at(25))).toBe("Sending: 25 percent");
        expect(sendAnnouncement(at(74))).toBe("Sending: 50 percent");
        expect(sendAnnouncement(at(100))).toBe("Sending: 100 percent");
    });
});

describe("stepState", () => {
    it("follows phase, send and files", () => {
        const of = (phase, sending, received) =>
            stepState({ phase, sending, received });
        expect(of("collecting", false, 0)).toBe("empty");
        expect(of("collecting", true, 0)).toBe("sending");
        expect(of("collecting", true, 9)).toBe("sending");
        expect(of("collecting", false, 9)).toBe("received");
        expect(of("preparing", false, 9)).toBe("launched");
        expect(of("review", false, 9)).toBe("launched");
        expect(of("written", false, 9)).toBe("closed");
    });
});

describe("foldersOf", () => {
    const row = (dir, name, id) => ({ relative_dir: dir, name, id });

    it("strips the common prefix and groups loose files by extension", () => {
        const folders = foldersOf([
            row("lot/XRF", "a.spx", "1"),
            row("lot/XRF", "b.spx", "2"),
            row("lot/FORS", "c.asd", "3"),
            row("", "d.mca", "4"),
        ]);
        expect(folders.map((f) => f.label)).toEqual(["FORS", "XRF", ".mca"]);
        expect(folders[1]).toMatchObject({
            key: "lot/XRF",
            count: 2,
            ids: ["1", "2"],
            exts: [".spx"],
        });
        expect(folders[2]).toMatchObject({
            count: 1,
            ids: ["4"],
            exts: [".mca"],
        });
    });

    it("keeps the last segment of a single folder", () => {
        const [only] = foldersOf([row("lot/XRF", "a.spx", "1")]);
        expect(only.label).toBe("XRF");
    });

    it("keeps whole paths when a folder holds the others", () => {
        const labels = foldersOf([
            row("lot", "a.spx", "1"),
            row("lot/XRF", "b.spx", "2"),
        ]).map((f) => f.label);
        expect(labels).toEqual(["lot", "lot/XRF"]);
    });

    it("lists the extensions of a folder, sorted", () => {
        const [folder] = foldersOf([
            row("x/y", "a.SPX", "1"),
            row("x/y", "b.asd", "2"),
        ]);
        expect(folder.exts).toEqual([".asd", ".spx"]);
    });

    it("is empty without files", () => {
        expect(foldersOf([])).toEqual([]);
    });
});

describe("folderState", () => {
    const folder = { ids: ["1", "2"] };

    it("is none, some or all", () => {
        expect(folderState(folder, new Set())).toBe("none");
        expect(folderState(folder, new Set(["2", "9"]))).toBe("some");
        expect(folderState(folder, new Set(["1", "2"]))).toBe("all");
    });
});

describe("refusalSummary", () => {
    it("sums the parts with the server labels", () => {
        const summary = refusalSummary([
            {
                name: "a.pdf",
                reason: "type_not_allowed",
                label: "Type refusé.",
            },
            {
                name: "b.xlsx",
                reason: "type_not_allowed",
                label: "Type refusé.",
            },
            { name: "c.asd", reason: "duplicate", label: "Déjà là." },
        ]);
        expect(summary.total).toBe(3);
        expect(summary.parts).toEqual([
            {
                reason: "type_not_allowed",
                label: "Type refusé.",
                count: 2,
                names: ["a.pdf", "b.xlsx"],
            },
            {
                reason: "duplicate",
                label: "Déjà là.",
                count: 1,
                names: ["c.asd"],
            },
        ]);
    });

    it("is empty without rows", () => {
        expect(refusalSummary([])).toEqual({ total: 0, parts: [] });
    });
});

describe("mergeRefusals", () => {
    it("adds rows once per name and reason", () => {
        const known = [{ name: "a.pdf", reason: "type_not_allowed" }];
        const merged = mergeRefusals(known, [
            { name: "a.pdf", reason: "type_not_allowed" },
            { name: "a.pdf", reason: "duplicate" },
            { name: "b.pdf", reason: "type_not_allowed" },
            { name: "b.pdf", reason: "type_not_allowed" },
        ]);
        expect(merged.map((r) => `${r.name}:${r.reason}`)).toEqual([
            "a.pdf:type_not_allowed",
            "a.pdf:duplicate",
            "b.pdf:type_not_allowed",
        ]);
    });
});

describe("limitsLine", () => {
    it("reads the run's file count and the per-file size in MB", () => {
        expect(limitsLine({ run_files: 500, file_bytes: 26214400 })).toBe(
            "Up to 500 files, 25 MB per file; subfolders are kept.",
        );
    });

    it("is empty without limits", () => {
        expect(limitsLine(null)).toBe("");
        expect(limitsLine({ file_bytes: 1 })).toBe("");
    });
});

describe("storedGroups", () => {
    const answer = {
        formats: [
            {
                format: "opus",
                label: "OPUS",
                files: [
                    {
                        file_id: "f1",
                        name: "a.0",
                        analysis_id: "x",
                        editable: true,
                        selected: true,
                    },
                    {
                        file_id: "f2",
                        name: "b.1",
                        analysis_id: "x",
                        editable: true,
                        selected: false,
                    },
                    {
                        file_id: "f3",
                        name: "c.2",
                        analysis_id: "y",
                        editable: false,
                        selected: false,
                    },
                ],
            },
            {
                format: "spa",
                label: ".SPA",
                files: [
                    {
                        file_id: "f4",
                        name: "d.spa",
                        analysis_id: "z",
                        editable: false,
                        selected: false,
                    },
                ],
            },
        ],
    };

    it("counts files, analyses and the selection, leaving out what is not editable", () => {
        const [opus] = storedGroups(answer);
        expect(opus).toMatchObject({
            key: "opus",
            label: "OPUS",
            count: 2,
            analyses: 1,
            example: "a.0",
            selected: 1,
            skipped: 1,
            checked: false,
            fileIds: ["f1", "f2"],
        });
    });

    it("checks a group when every editable file is selected", () => {
        const all = {
            formats: [
                {
                    format: "asd",
                    files: [
                        {
                            file_id: "f1",
                            name: "a.asd",
                            analysis_id: "x",
                            editable: true,
                            selected: true,
                        },
                    ],
                },
            ],
        };
        expect(storedGroups(all)[0].checked).toBe(true);
    });

    it("drops a group with nothing editable and names an unknown extension", () => {
        const groups = storedGroups(answer);
        expect(groups.map((g) => g.key)).toEqual(["opus"]);
        const spa = storedGroups({
            formats: [
                {
                    format: "spa",
                    label: ".SPA",
                    files: [
                        {
                            file_id: "f",
                            name: "n.spa",
                            analysis_id: "a",
                            editable: true,
                            selected: false,
                        },
                    ],
                },
            ],
        });
        expect(spa[0].label).toBe(".SPA");
    });

    it("shows the label the server sends, never a product name of its own", () => {
        const one = (group) =>
            storedGroups({
                formats: [
                    {
                        ...group,
                        files: [
                            {
                                file_id: "f",
                                name: "n",
                                analysis_id: "a",
                                editable: true,
                                selected: false,
                            },
                        ],
                    },
                ],
            })[0].label;
        expect(one({ format: "mca", label: ".MCA" })).toBe(".MCA");
        expect(one({ format: "mca" })).toBe("mca");
    });

    it("tells that nothing is stored", () => {
        expect(storedGroups({ formats: [] })).toEqual([]);
        expect(storedGroups(null)).toEqual([]);
    });
});

describe("readCount", () => {
    it("adds the uploads and the selected stored files", () => {
        expect(readCount(4, [{ selected: 2 }, { selected: 1 }])).toBe(7);
        expect(readCount(0, [])).toBe(0);
    });
});

describe("isReadOnly and filesValue", () => {
    it("is read-only from review onwards", () => {
        for (const p of ["review", "writing", "written", "undoing", "undone"]) {
            expect(isReadOnly(p)).toBe(true);
        }
        expect(isReadOnly("collecting")).toBe(false);
        expect(isReadOnly("preparing")).toBe(true);
    });

    it("builds the history value", () => {
        expect(filesValue("r1", 7)).toEqual({ run_id: "r1", files: 7 });
    });
});

describe("createUnloadGuard", () => {
    const fakeWindow = () => {
        const listeners = new Set();
        return {
            listeners,
            addEventListener: vi.fn((name, fn) => listeners.add(fn)),
            removeEventListener: vi.fn((name, fn) => listeners.delete(fn)),
        };
    };

    it("asks the browser to confirm while active, once", () => {
        const win = fakeWindow();
        const guard = createUnloadGuard(win);
        guard.set(true);
        guard.set(true);
        expect(win.listeners.size).toBe(1);
        const event = { preventDefault: vi.fn(), returnValue: undefined };
        [...win.listeners][0](event);
        expect(event.preventDefault).toHaveBeenCalled();
        guard.set(false);
        expect(win.listeners.size).toBe(0);
    });

    it("dispose removes it", () => {
        const win = fakeWindow();
        const guard = createUnloadGuard(win);
        guard.set(true);
        guard.dispose();
        expect(win.listeners.size).toBe(0);
    });
});

describe("uploadPercent", () => {
    it("is the share of files sent, rounded down", () => {
        expect(uploadPercent({ sentFiles: 1, totalFiles: 3 })).toBe("33%");
        expect(uploadPercent({ sentFiles: 3, totalFiles: 3 })).toBe("100%");
    });
    it("is zero without a total or a progress", () => {
        expect(uploadPercent({ sentFiles: 0, totalFiles: 0 })).toBe("0%");
        expect(uploadPercent(null)).toBe("0%");
    });
});

describe("sourcesFor", () => {
    it("keeps the sources while files are stored", () => {
        const current = { a: false, b: true };
        expect(sourcesFor(current, true)).toBe(current);
    });
    it("turns b off when nothing is stored, and a on when that left none", () => {
        expect(sourcesFor({ a: true, b: true }, false)).toEqual({
            a: true,
            b: false,
        });
        expect(sourcesFor({ a: false, b: true }, false)).toEqual({
            a: true,
            b: false,
        });
    });
    it("leaves a choice that already excludes b", () => {
        const current = { a: false, b: false };
        expect(sourcesFor(current, false)).toBe(current);
    });
});

describe("storedTotals", () => {
    it("sums files, selection and left-out files over the groups", () => {
        expect(
            storedTotals([
                { count: 2, selected: 1, skipped: 0 },
                { count: 3, selected: 3, skipped: 2 },
            ]),
        ).toEqual({ count: 5, selected: 4, skipped: 2 });
        expect(storedTotals([])).toEqual({ count: 0, selected: 0, skipped: 0 });
    });
});

describe("readable", () => {
    const base = {
        phase: "collecting",
        received: 2,
        selected: 0,
        sending: false,
        busy: false,
    };

    it("needs a collecting run, files and no send", () => {
        expect(readable(base)).toBe(true);
        expect(readable({ ...base, received: 0, selected: 3 })).toBe(true);
        expect(readable({ ...base, received: 0 })).toBe(false);
        expect(readable({ ...base, sending: true })).toBe(false);
        expect(readable({ ...base, busy: true })).toBe(false);
        for (const phase of ["preparing", "review", "writing", "gone"]) {
            expect(readable({ ...base, phase })).toBe(false);
        }
    });
});

describe("foldersOf field", () => {
    it("groups by another folder property and keeps relative_dir by default", () => {
        const rows = [
            { folder: "lot/XRF", name: "a.png", id: "1" },
            { folder: "", name: "b.tif", id: "2" },
        ];
        const folders = foldersOf(rows, "folder");
        expect(folders.map((f) => f.label)).toEqual(["XRF", ".tif"]);
        expect(folders[0]).toMatchObject({ key: "lot/XRF", ids: ["1"] });
        expect(foldersOf(rows).map((f) => f.label)).toEqual([".png", ".tif"]);
    });
});
