import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    createUnloadGuard,
    filesValue,
    labView,
    recognisedTable,
    isReadOnly,
    prepareProgress,
    isRead,
    readCount,
    refusalGroups,
    storedGroups,
    toggleSource,
    uploadLine,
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

    it("ignores a side that is off-limits", () => {
        expect(
            toggleSource({ a: true, b: false }, "b", { bAllowed: false }),
        ).toEqual({ a: true, b: false });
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

describe("uploadLine", () => {
    it("reads N / M files sent and K packages", () => {
        expect(
            uploadLine({
                sentFiles: 3,
                totalFiles: 120,
                chunksDone: 1,
                chunks: 3,
            }),
        ).toBe("3 / 120 files sent · 3 packages");
    });

    it("uses the singular for one", () => {
        expect(
            uploadLine({
                sentFiles: 1,
                totalFiles: 1,
                chunksDone: 1,
                chunks: 1,
            }),
        ).toBe("1 / 1 file sent · 1 package");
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

describe("prepareProgress", () => {
    it("counts prepared and failed against the total, with the recent names", () => {
        const progress = prepareProgress(
            { total: 10, prepared: 3, failed: 1, queued: 5, claimed: 1 },
            [{ name: "a" }, { name: "b" }],
        );
        expect(progress).toEqual({
            done: 4,
            total: 10,
            percent: 40,
            names: ["a", "b"],
        });
    });

    it("is zero without a count", () => {
        expect(prepareProgress({}, undefined)).toEqual({
            done: 0,
            total: 0,
            percent: 0,
            names: [],
        });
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

describe("recognisedTable", () => {
    const row = (extra) => ({
        id: "x",
        name: "n",
        format: null,
        content_family: null,
        outcome: "csv",
        ...extra,
    });

    it("names each format, its clue, its technique and its count", () => {
        const table = recognisedTable([
            row({ format: "asd", content_family: "fors" }),
            row({ format: "asd", content_family: "fors" }),
            row({ format: "csv" }),
            row({ format: "renishaw_wdf", content_family: "raman" }),
            row({ outcome: "not_measure" }),
        ]);
        expect(table.notMeasure).toBe(1);
        expect(table.rows[0]).toEqual({
            format: "asd",
            label: "ASD (FieldSpec)",
            clue: "Binary signature",
            reader: true,
            technique: "FORS",
            count: 2,
        });
        const csv = table.rows.find((r) => r.format === "csv");
        expect(csv.technique).toBeNull();
        const wdf = table.rows.find((r) => r.format === "renishaw_wdf");
        expect(wdf.reader).toBe(false);
        expect(wdf.technique).toBe("Raman");
    });

    it("keeps an unknown format as the server wrote it", () => {
        const [unknown] = recognisedTable([row({ format: "zzz" })]).rows;
        expect(unknown).toMatchObject({ label: "zzz", clue: "", reader: true });
    });

    it("reads the catalogue for the clue and the technique", () => {
        mocked.default.translations = {
            mfClueBinary: "Signature binaire",
            mfFamilyFors: "FORS (fr)",
        };
        const [asd] = recognisedTable([
            row({ format: "asd", content_family: "fors" }),
        ]).rows;
        expect(asd.clue).toBe("Signature binaire");
        expect(asd.technique).toBe("FORS (fr)");
    });
});

describe("labView", () => {
    it("words each kind of row", () => {
        const view = labView([
            { names: ["a.csv"], kind: "aside", reason: "" },
            { names: ["b.csv"], kind: "ok", reason: "" },
            { names: ["c.csv"], kind: "refused", reason: "Rows differ." },
            { names: ["d.wdf", "d.csv"], kind: "pair", reason: "" },
        ]);
        expect(view.map((r) => r.kind)).toEqual([
            "aside",
            "ok",
            "refused",
            "pair",
        ]);
        expect(view[0].text).toBe(
            "Set aside: a raw file gets one CSV, our conversion is written.",
        );
        expect(view[1].text).toBe("CSV checked, written as it is.");
        expect(view[2].text).toBe("Refused: Rows differ.");
        expect(view[3].text).toBe(
            "Written together, without conversion (no reader for this format).",
        );
        expect(view[3].names).toEqual(["d.wdf", "d.csv"]);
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

describe("isRead", () => {
    it("is true in review, writing and written, false before and after", () => {
        for (const phase of ["review", "writing", "written"]) {
            expect(isRead(phase)).toBe(true);
        }
        for (const phase of [
            "collecting",
            "preparing",
            "undoing",
            "undone",
            "gone",
        ]) {
            expect(isRead(phase)).toBe(false);
        }
    });
});
