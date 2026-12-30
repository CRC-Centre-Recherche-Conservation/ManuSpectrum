import { describe, expect, it } from "vitest";

import {
    actionLabel,
    depositLimits,
    decisionOf,
    depositPhase,
    fileActions,
    fileView,
    filterLabel,
    newFiles,
    pageQuery,
    sendOrder,
} from "./files";

const REVIEW = { state: "review" };
const file = (extra = {}) => ({
    id: "f1",
    name: "a.mca",
    folder: "x",
    nature: "measure",
    outcome: "csv",
    state: "prepared",
    decision: "ready",
    cause: null,
    display: { config_id: "c1", name: "XY", source: "technique", auto: true },
    technique: { family: "fors", preset: "fors" },
    converted: false,
    added: false,
    alert: false,
    kept: false,
    error: "",
    error_label: "",
    reason: "",
    reason_label: "",
    ...extra,
});

describe("fileView", () => {
    it.each(["table", "annotations"])(
        "says a removed %s is no longer read",
        (nature) => {
            const view = fileView(
                file({ nature, decision: "aside", removed: true }),
            );
            expect(view.state).toEqual({
                key: "removed",
                text: "Removed: not read",
                tone: "aside",
            });
            expect(fileView(file({ nature })).state.key).not.toBe("removed");
        },
    );

    it.each(["table", "annotations"])(
        "says nothing of a %s the campaign reads, whatever the pipeline stored",
        (nature) => {
            const view = fileView(file({ nature, decision: "aside" }));
            expect(view.state.key).toBe("none");
            expect(view.state.tone).toBe("none");
        },
    );

    it.each([
        [{ converted: true }, "converted", "converted"],
        [{}, "csv", "CSV"],
        [{ outcome: "raw_only" }, "raw_only", "raw only"],
        [{ outcome: "unreadable" }, "unreadable", "unreadable"],
        [{ outcome: "unsupported" }, "unsupported", "not supported"],
        [{ decision: "aside" }, "aside", "Excluded"],
        [
            { alert: true },
            "alert",
            "Excluded: its name contains a control keyword (test, blank, reference)",
        ],
        [{ alert: true, kept: true }, "kept", "included again"],
        [{ state: "failed", error_label: "Broken" }, "failed", "Broken"],
        [{ state: "failed" }, "failed", "Failed"],
    ])("%j reads as %s", (extra, key, text) => {
        const view = fileView(file(extra));
        expect([view.state.key, view.state.text]).toEqual([key, text]);
    });

    it("gives each state the tone of a badge", () => {
        const tone = (extra) => fileView(file(extra)).state.tone;
        expect(tone({ converted: true })).toBe("ready");
        expect(tone({ decision: "aside" })).toBe("aside");
        expect(tone({ state: "failed" })).toBe("failed");
        expect(tone({ outcome: "raw_only" })).toBe("none");
    });

    it("says a file the analysis already holds, with the server's cause", () => {
        const view = fileView(
            file({
                cause: { code: "already_provided", label: "Already provided" },
            }),
        );
        expect(view.notes).toEqual([
            "already in the analysis",
            "Already provided",
        ]);
    });

    it("shows the reason a photo the macro/micro card refuses is set aside, whatever its cause code", () => {
        const view = fileView(
            file({
                nature: "image",
                outcome: "",
                decision: "aside",
                cause: {
                    code: "closeup_refused",
                    label: "This image is larger than the card accepts.",
                },
            }),
        );
        expect(view.state.key).toBe("aside");
        expect(view.notes).toEqual([
            "This image is larger than the card accepts.",
        ]);
    });

    it("names a document set aside at deposit, which has no id", () => {
        const view = fileView(
            file({
                id: null,
                nature: "document",
                outcome: "not_measure",
                decision: "aside",
                state: "refused",
            }),
        );
        expect(view.state.key).toBe("document");
        expect(view.natureText).toBe("Document");
    });

    it("shows the nature of a file that is not a measurement", () => {
        expect(fileView(file({ nature: "image" })).natureText).toBe("Image");
        expect(fileView(file({ nature: "table" })).natureText).toBe("Table");
        expect(fileView(file({ nature: "annotations" })).natureText).toBe(
            "Annotate-On export",
        );
        expect(fileView(file({ nature: "image" })).state.key).toBe("none");
    });

    it("keeps the folder and the name as text", () => {
        const view = fileView(file({ name: "<b>x</b>.mca", folder: "<i>" }));
        expect(view.name).toBe("<b>x</b>.mca");
        expect(view.folder).toBe("<i>");
    });
});

describe("decisionOf", () => {
    it("sends the table actions as aside and restore, the others as they are", () => {
        expect(decisionOf("remove_table")).toBe("aside");
        expect(decisionOf("restore_table")).toBe("restore");
        expect(decisionOf("keep")).toBe("keep");
    });
});

describe("fileActions", () => {
    it.each(["table", "annotations"])(
        "offers « remove this table » alone on a %s of a run in review",
        (nature) => {
            expect(
                fileActions(file({ nature, decision: "aside" }), REVIEW),
            ).toEqual(["remove_table"]);
        },
    );

    it("offers « put back » alone on a table removed from the run", () => {
        const table = file({ nature: "table", decision: "aside" });
        expect(fileActions({ ...table, removed: true }, REVIEW)).toEqual([
            "restore_table",
        ]);
    });

    it("words that action as the table coming back, not as a proposal", () => {
        expect(actionLabel("restore_table")).toBe("Include this table again");
        expect(actionLabel("restore")).toBe("Include again");
    });

    it("words the exclusion as an action and the way back as « Include again »", () => {
        expect(actionLabel("aside")).toBe("Exclude");
        expect(actionLabel("restore")).toBe(actionLabel("keep"));
    });

    it("words the table actions of an Annotate-On export as an export's", () => {
        const exported = { nature: "annotations" };
        expect(actionLabel("remove_table", exported)).toBe(
            "Remove this export",
        );
        expect(actionLabel("restore_table", exported)).toBe(
            "Include this export again",
        );
        expect(actionLabel("remove_table", { nature: "table" })).toBe(
            "Remove this table",
        );
        expect(actionLabel("remove_table")).toBe("Remove this table");
    });

    it("does not say « no analysis matches » of a file before any analysis exists", () => {
        const view = fileView(
            file({
                cause: {
                    code: "no_analysis",
                    label: "No analysis matches this file.",
                },
            }),
        );
        expect(view.notes).toEqual([]);
    });

    it("offers nothing on a table outside review or without an id", () => {
        const table = file({ nature: "table", decision: "aside" });
        expect(fileActions(table, { state: "written" })).toEqual([]);
        expect(fileActions({ ...table, id: null }, REVIEW)).toEqual([]);
    });

    it("offers a display and set aside on a readable measurement", () => {
        expect(fileActions(file(), REVIEW)).toEqual(["display", "aside"]);
    });

    it("offers « add » only for a file the analysis already holds, until it is added", () => {
        const already = file({
            cause: { code: "already_provided", label: "x" },
        });
        expect(fileActions(already, REVIEW)).toContain("add");
        expect(fileActions({ ...already, added: true }, REVIEW)).not.toContain(
            "add",
        );
        expect(fileActions(file(), REVIEW)).not.toContain("add");
    });

    it("offers « keep » only for an alert word that was not put back", () => {
        expect(fileActions(file({ alert: true }), REVIEW)).toEqual(["keep"]);
        expect(fileActions(file({ alert: true, kept: true }), REVIEW)).toEqual([
            "display",
            "aside",
        ]);
        expect(fileActions(file(), REVIEW)).not.toContain("keep");
    });

    it("offers the raw file alone for a converted file or a reading that failed", () => {
        expect(fileActions(file({ converted: true }), REVIEW)).toContain(
            "raw_only",
        );
        expect(
            fileActions(
                file({
                    outcome: "unreadable",
                    cause: { code: "unreadable_raw", label: "x" },
                }),
                REVIEW,
            ),
        ).toEqual(["raw_only", "aside"]);
        expect(
            fileActions(file({ converted: true, outcome: "raw_only" }), REVIEW),
        ).not.toContain("raw_only");
    });

    it("restores what was set aside instead of setting it aside again", () => {
        expect(fileActions(file({ decision: "aside" }), REVIEW)).toEqual([
            "display",
            "restore",
        ]);
    });

    it("offers nothing outside review, for a document or for another nature", () => {
        for (const state of [
            "collecting",
            "preparing",
            "writing",
            "written",
            "undoing",
            "undone",
        ]) {
            expect(fileActions(file({ alert: true }), { state })).toEqual([]);
        }
        expect(fileActions(file({ id: null }), REVIEW)).toEqual([]);
        expect(fileActions(file({ nature: "image" }), REVIEW)).toEqual([]);
        expect(fileActions(file(), null)).toEqual([]);
    });
});

describe("pageQuery and filters", () => {
    it("asks the server for one page of a filter", () => {
        expect(pageQuery("all", 1)).toEqual({ page: 1 });
        expect(pageQuery("unplaced", 2)).toEqual({ page: 2, unplaced: true });
        expect(pageQuery("aside", 3)).toEqual({ page: 3, aside: true });
        expect(pageQuery("nonsense", 0)).toEqual({ page: 1 });
    });

    it("words the filters and the actions", () => {
        expect(filterLabel("all")).toBe("All");
        expect(filterLabel("unplaced")).toBe("Not linked");
        expect(filterLabel("aside")).toBe("Excluded");
        expect(actionLabel("keep")).toBe("Include again");
        expect(actionLabel("display")).toBe("Choose a display…");
    });
});

describe("the deposit", () => {
    it("holds the deposit open while the run can still take files", () => {
        expect(depositPhase("review")).toBe("collecting");
        expect(depositPhase("collecting")).toBe("collecting");
        expect(depositPhase("preparing")).toBe("preparing");
        expect(depositPhase("written")).toBe("written");
    });

    it("gives each nature its own size limit and lets an image travel alone", () => {
        const limits = {
            file_bytes: 50,
            image_bytes: 100,
            table_bytes: 20,
        };
        const { fileBytes, aloneBytes } = depositLimits(() => limits);
        const entry = (name) => ({ file: { name, size: 1 } });
        expect(fileBytes(entry("a.TIF"))).toBe(100);
        expect(fileBytes(entry("t.xlsx"))).toBe(20);
        expect(fileBytes(entry("s.mca"))).toBe(50);
        expect(fileBytes(entry("t.csv"))).toBe(50);
        expect(aloneBytes(entry("a.jpg"))).toBe(100);
        expect(aloneBytes(entry("s.mca"))).toBe(0);
    });

    it("falls back to the measurement limit when the server names no other", () => {
        const { fileBytes, aloneBytes } = depositLimits(() => ({
            file_bytes: 50,
        }));
        expect(fileBytes({ file: { name: "a.png" } })).toBe(50);
        expect(aloneBytes({ file: { name: "a.png" } })).toBe(0);
    });
});

describe("newFiles", () => {
    it("counts the files deposited since the last reading, in review only", () => {
        const run = (state, total) => ({ state, counts: { total } });
        expect(newFiles(run("review", 14), 10)).toBe(4);
        expect(newFiles(run("review", 10), 10)).toBe(0);
        expect(newFiles(run("review", 8), 10)).toBe(0);
        expect(newFiles(run("collecting", 14), 0)).toBe(0);
        expect(newFiles(run("written", 14), 10)).toBe(0);
        expect(newFiles(null, 10)).toBe(0);
    });
});

describe("images in the files panel", () => {
    const isolated = (mode, target = "MA-12", extra = {}) =>
        file({
            id: "i1",
            name: "mac.jpg",
            nature: "image",
            outcome: "",
            closeup: { mode, target },
            ...extra,
        });

    it("offers the other closeup mode to an isolated image in review", () => {
        expect(fileActions(isolated("own"), REVIEW)).toEqual(["attach"]);
        expect(fileActions(isolated("attach"), REVIEW)).toEqual(["own"]);
        expect(fileActions(isolated("own", null), REVIEW)).toEqual([]);
        expect(fileActions(isolated("own"), { state: "written" })).toEqual([]);
    });

    it("offers nothing to a grouped image", () => {
        expect(
            fileActions(isolated("own", null, { closeup: null }), REVIEW),
        ).toEqual([]);
    });

    it("words the two actions", () => {
        expect(actionLabel("attach")).toBe("Attach to a measurement");
        expect(actionLabel("own")).toBe("Separate analysis");
    });

    it("tells in the notes what an isolated image is", () => {
        expect(fileView(isolated("attach")).notes).toEqual([
            "Macro/micro view of the measurement MA-12",
        ]);
        expect(fileView(isolated("own")).notes).toEqual([
            "Separate macro/micro analysis",
        ]);
        expect(
            fileView(isolated("own", null, { closeup: null })).notes,
        ).toEqual([]);
    });
});

describe("sendOrder", () => {
    const names = (entries) => entries.map((e) => e.file.name);
    const entries = (...list) =>
        list.map((name) => ({ file: { name }, relativeDir: "" }));

    it("sends tables first, then measurement files, then images, each by name", () => {
        const dropped = entries(
            "b.TIF",
            "z.mca",
            "points.xlsx",
            "a.jpg",
            "export.CSV",
            "maps.zip",
            "a.spx",
            "old.xls",
            "sheet.ods",
            "rows.tsv",
            "list.txt",
        );
        expect(names(sendOrder(dropped))).toEqual([
            "export.CSV",
            "list.txt",
            "old.xls",
            "points.xlsx",
            "rows.tsv",
            "sheet.ods",
            "a.spx",
            "maps.zip",
            "z.mca",
            "a.jpg",
            "b.TIF",
        ]);
    });

    it("orders same names by folder and leaves the drop untouched", () => {
        const dropped = [
            { file: { name: "a.mca" }, relativeDir: "y" },
            { file: { name: "a.mca" }, relativeDir: "x" },
        ];
        expect(sendOrder(dropped).map((e) => e.relativeDir)).toEqual([
            "x",
            "y",
        ]);
        expect(dropped.map((e) => e.relativeDir)).toEqual(["y", "x"]);
    });
});
