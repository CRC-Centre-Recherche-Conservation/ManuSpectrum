import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    announced,
    announcedOf,
    barOf,
    createValue,
    goToLabel,
    blockerGroups,
    canCreate,
    compare,
    createConfirmText,
    createLabel,
    differenceRows,
    heldQuestion,
    heldText,
    isStopped,
    moreText,
    planMetrics,
    publicNotice,
    progressLine,
    positionsLine,
    rowLines,
    statusTitle,
    uncheckedText,
    STOPPED_SENTENCE,
    stateNote,
    visibilityText,
    warningLines,
} from "./plan";
import { stoppedNote } from "../measurement-files/run-step";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
    document.documentElement.lang = "en";
});

const COUNTS = {
    create: 3,
    complete: 1,
    nothing: 2,
    blocked: 2,
    components: 4,
    samples: 5,
    zones: 6,
    zones_estimated: 1,
    zones_unchecked: 0,
    zones_to_check: 2,
    written: 0,
    files: 9,
};

const planned = (row, extra = {}) => ({
    row,
    analysis_id: null,
    name: null,
    action: "create",
    blockers: [],
    differences: [],
    warnings: [],
    creates: [],
    tiles: [],
    ...extra,
});

const PLAN = {
    counts: COUNTS,
    warnings: [
        { code: "spots_close", rows: ["a", "b"] },
        { code: "names_shared", name: "FORS 3", rows: ["a", "c"] },
        { code: "names_shared", name: "XRF 1", rows: ["d", "e"] },
    ],
    rows: [
        planned("a", {
            name: { en: "FORS 3 - f12r", fr: "FORS 3 - f12r (fr)" },
        }),
        planned("b", {
            action: "blocked",
            blockers: ["conflict", "not_editable"],
        }),
        planned("c", {
            action: "complete",
            analysis_id: "x",
            differences: [
                { field: "date", stored: "2026-02-11", yours: "2026-02-12" },
                { field: "operators", stored: ["u1"], yours: ["u1", "u2"] },
            ],
            warnings: ["zone_differs"],
        }),
        planned("d", {
            action: "blocked",
            blockers: ["conflict"],
            warnings: ["zone_differs"],
        }),
        planned("e", { action: "nothing" }),
    ],
    labels: {
        blockers: {
            conflict: "Conflicting values between sources.",
            not_editable: "You may not edit.",
        },
        warnings: {
            zone_differs: "Another position is held.",
            spots_close: "Two spots are close.",
            names_shared: "Several analyses will have the same name.",
        },
    },
};

const ROWS = [
    { id: "a", state: "ready", cells: { code: { value: "FORS_3" } } },
    { id: "b", state: "draft", cells: { code: { value: "XRF_1" } } },
    { id: "c", state: "ready", cells: { code: { value: "FORS_4" } } },
    { id: "d", state: "written", cells: { code: { value: "RAMAN_1" } } },
    {
        id: "e",
        state: "failed",
        error: { code: "write_failed", label: "Recording failed; try again." },
        cells: {},
    },
];

describe("planMetrics", () => {
    it("lists the analyses to create and complete first, then the rest", () => {
        const lines = planMetrics(COUNTS);
        expect(lines.map((l) => [l.key, l.value])).toEqual([
            ["create", 3],
            ["complete", 1],
            ["nothing", 2],
            ["blocked", 2],
            ["components", 4],
            ["samples", 5],
            ["zones", 6],
            ["zones_to_check", 2],
            ["files", 9],
        ]);
        expect(lines.map((l) => l.tone)).toEqual([
            "primary",
            "primary",
            "plain",
            "alert",
            "plain",
            "plain",
            "plain",
            "alert",
            "plain",
        ]);
        expect(lines[0].label).toBe("analyses to create");
    });

    it("keeps the blocked line plain at zero and counts a missing key as zero", () => {
        const lines = planMetrics({ create: 1 });
        expect(lines.find((l) => l.key === "blocked").tone).toBe("plain");
        expect(lines.find((l) => l.key === "files").value).toBe(0);
        expect(planMetrics(undefined)).toHaveLength(9);
        expect(lines.find((l) => l.key === "zones_to_check")).toMatchObject({
            value: 0,
            tone: "plain",
            label: "positions to check",
        });
    });
});

describe("blockerGroups", () => {
    it("sends a position nobody checked to the image step", () => {
        const groups = blockerGroups({
            rows: [planned("a", { blockers: ["position_unchecked"] })],
            labels: { blockers: { position_unchecked: "Check the position." } },
        });
        expect(groups).toEqual([
            {
                code: "position_unchecked",
                label: "Check the position.",
                rows: ["a"],
                count: 1,
                countText: "1 measurement",
                codes: [],
                step: "ac-image",
            },
        ]);
    });

    it("groups the rows by code with the server's sentence and the step that settles it", () => {
        expect(blockerGroups(PLAN, ROWS)).toEqual([
            {
                code: "conflict",
                label: "Conflicting values between sources.",
                rows: ["b", "d"],
                count: 2,
                countText: "2 measurements",
                codes: ["XRF_1", "RAMAN_1"],
                step: "ac-table",
            },
            {
                code: "not_editable",
                label: "You may not edit.",
                rows: ["b"],
                count: 1,
                countText: "1 measurement",
                codes: ["XRF_1"],
                step: "ac-data",
            },
        ]);
    });

    it("sends what the table does not name to the table and falls back to the code", () => {
        const groups = blockerGroups({
            rows: [planned("a", { blockers: ["brand_new"] })],
            labels: { blockers: {} },
        });
        expect(groups).toEqual([
            {
                code: "brand_new",
                label: "brand_new",
                rows: ["a"],
                count: 1,
                countText: "1 measurement",
                codes: [],
                step: "ac-table",
            },
        ]);
        expect(blockerGroups(null)).toEqual([]);
    });
});

describe("warningLines", () => {
    it("counts the rows of each row warning, then the pairs and the shared names", () => {
        expect(warningLines(PLAN)).toEqual([
            {
                code: "zone_differs",
                label: "Another position is held.",
                detail: "2 measurements",
            },
            {
                code: "spots_close",
                label: "Two spots are close.",
                detail: "1 pair",
            },
            {
                code: "names_shared",
                label: "Several analyses will have the same name.",
                detail: "FORS 3, XRF 1",
            },
        ]);
    });

    it("words the grouping warnings with the server's sentences", () => {
        const lines = warningLines({
            rows: [
                planned("a", { warnings: ["imaging_without_images"] }),
                planned("b", { warnings: ["point_images_only"] }),
            ],
            warnings: [],
            labels: {
                warnings: {
                    imaging_without_images: "An imaging analysis has no image.",
                    point_images_only: "Only images: they become views.",
                },
            },
        });
        expect(lines.map((line) => [line.code, line.label])).toEqual([
            ["imaging_without_images", "An imaging analysis has no image."],
            ["point_images_only", "Only images: they become views."],
        ]);
    });

    it("is empty for a plan without a warning", () => {
        expect(
            warningLines({ rows: [planned("a")], warnings: [], labels: {} }),
        ).toEqual([]);
    });
});

describe("differenceRows", () => {
    it("names the row, the field and both values; a list shows as its size", () => {
        expect(differenceRows(PLAN, ROWS)).toEqual([
            {
                row: "c",
                code: "FORS_4",
                field: "date",
                label: "Measurement date",
                stored: "2026-02-11",
                yours: "2026-02-12",
            },
            {
                row: "c",
                code: "FORS_4",
                field: "operators",
                label: "Operators",
                stored: "1 item",
                yours: "2 items",
            },
        ]);
    });

    it("shows the names of a list of records, joined, and the field's word for a record the person may not read", () => {
        const named = {
            rows: [
                planned("c", {
                    differences: [
                        {
                            field: "operators",
                            stored: ["u1"],
                            yours: ["u1", "u2", "u3"],
                            stored_names: ["Ada Lovelace"],
                            yours_names: ["Ada Lovelace", "", "Alan Turing"],
                        },
                        {
                            field: "place",
                            stored: ["p1"],
                            yours: ["p2"],
                            stored_names: [""],
                            yours_names: ["Lyon"],
                        },
                    ],
                }),
            ],
        };
        const [operators, place] = differenceRows(named, ROWS);
        expect([operators.stored, operators.yours]).toEqual([
            "Ada Lovelace",
            "Ada Lovelace, Operators, Alan Turing",
        ]);
        expect([place.stored, place.yours]).toEqual(["Place", "Lyon"]);
    });

    it("keeps an unknown field as it is and a row with no code empty", () => {
        const odd = {
            rows: [
                planned("z", {
                    differences: [{ field: "other", stored: "a", yours: "b" }],
                }),
            ],
        };
        expect(differenceRows(odd, [])).toEqual([
            {
                row: "z",
                code: "",
                field: "other",
                label: "other",
                stored: "a",
                yours: "b",
            },
        ]);
    });
});

describe("rowLines", () => {
    it("says what each ready row will become and keeps the state of a written or failed one", () => {
        const lines = rowLines(PLAN, ROWS, { language: "fr" });
        expect(lines.map((l) => [l.code, l.badge.label, l.name])).toEqual([
            ["FORS_3", "will be created", "FORS 3 - f12r (fr)"],
            ["XRF_1", "blocked", ""],
            ["FORS_4", "will be completed", ""],
            ["RAMAN_1", "Recorded", ""],
            ["", "Error", ""],
        ]);
        expect(lines[4].detail).toBe("Recording failed; try again.");
        expect(lines[3].badge.css).toBe("mf-badge-written");
        expect(lines[4].badge.css).toBe("mf-badge-failed");
        expect(lines[0].badge.css).toBe("mf-b-ready");
    });

    it("never shows a written row whose images failed as Written alone: its badge says so and its reason shows", () => {
        const rows = [
            {
                id: "w",
                state: "written",
                error: {
                    code: "image_service",
                    label: "The image server refused the images.",
                },
                cells: { code: { value: "XRF_9" } },
            },
            {
                id: "x",
                state: "written",
                error: { code: "image_format", label: "" },
                cells: {},
            },
        ];
        const lines = rowLines(null, rows, { language: "en" });
        expect(lines[0].badge.label).toBe("Recorded; image publication failed");
        expect(lines[0].badge.css).toBe("mf-badge-failed");
        expect(lines[0].detail).toBe("The image server refused the images.");
        expect(lines[1].detail).toBe(
            "The images of this measurement could not be published.",
        );
    });

    it("a written row whose removal failed says so in its reason and is not badged as an image failure", () => {
        const rows = [
            {
                id: "u",
                state: "written",
                error: {
                    code: "undo_failed",
                    label: "The removal failed; try again.",
                },
                cells: {},
            },
            { id: "v", state: "written", error: { code: "undo_failed" } },
        ];
        const lines = rowLines(null, rows, { language: "en" });
        expect(lines[0].badge.label).not.toBe(
            "Recorded; image publication failed",
        );
        expect(lines[0].detail).toBe("The removal failed; try again.");
        expect(lines[1].badge.label).not.toBe(
            "Recorded; image publication failed",
        );
        expect(lines[1].detail).toBe("The removal failed; try again.");
    });

    it("falls back to English when the language has no name, and says unchanged", () => {
        const lines = rowLines(
            {
                rows: [
                    planned("a", { name: { en: "Only EN" } }),
                    planned("e", { action: "nothing" }),
                ],
            },
            [ROWS[0], { id: "e", state: "ready", cells: {} }],
            { language: "fr" },
        );
        expect(lines[0].name).toBe("Only EN");
        expect(lines[1].badge.label).toBe("left unchanged");
    });

    it("shows waiting rows without a plan, as the writing run has none", () => {
        const lines = rowLines(null, ROWS, { language: "en" });
        expect(lines.map((l) => l.badge.label)).toEqual([
            "Waiting",
            "Waiting",
            "Waiting",
            "Recorded",
            "Error",
        ]);
        expect(lines[0].badge.css).toBe("mf-badge");
    });

    it("says « Not written: blocked » for a ready row the write leaves out, not « Waiting »", () => {
        const skipped = rowLines(null, ROWS, {
            language: "en",
            state: "writing",
            options: { write_skipped: ["b", "a"] },
        });
        expect(skipped.map((l) => l.badge.label).slice(0, 3)).toEqual([
            "Not written: blocked",
            "Waiting",
            "Waiting",
        ]);
        expect(skipped[0].badge.css).toBe("mf-badge-failed");
        const over = rowLines(null, ROWS, { language: "en", state: "written" });
        expect(over[0].badge.label).toBe("Not written: blocked");
        expect(over[2].badge.label).toBe("Not written: blocked");
        expect(over[3].badge.label).toBe("Recorded");
    });
});

describe("heldQuestion", () => {
    const file = (id, extra = {}) => ({
        id,
        name: `${id}.csv`,
        cause: { code: "already_provided", label: "x" },
        decision: "pending",
        added: false,
        ...extra,
    });

    it("keeps the files the analysis holds that are neither added nor set aside", () => {
        const found = heldQuestion([
            file("a"),
            file("b", { added: true, decision: "ready" }),
            file("g", { added: true }),
            file("c", { decision: "aside" }),
            file("d", { cause: { code: "other", label: "y" } }),
            file("e", { cause: null }),
            file("f"),
        ]);
        expect(found).toEqual({
            ids: ["a", "f"],
            count: 2,
            names: ["a.csv", "f.csv"],
        });
    });

    it("is null when nothing is held, and words the count", () => {
        expect(heldQuestion([file("a", { decision: "aside" })])).toBeNull();
        expect(heldQuestion(undefined)).toBeNull();
        expect(heldText(1)).toBe(
            "1 file is already attached to its analysis. Attach it again or skip it?",
        );
        expect(heldText(3)).toBe(
            "3 files are already attached to their analysis. Attach them again or skip them?",
        );
    });
});

describe("announced and compare", () => {
    it("keeps only the numbers the comparison needs", () => {
        expect(announced(COUNTS)).toEqual({
            create: 3,
            complete: 1,
            components: 4,
            samples: 5,
            files: 9,
        });
        expect(announced(undefined)).toEqual({
            create: 0,
            complete: 0,
            components: 0,
            samples: 0,
            files: 0,
        });
    });

    const report = {
        created: 3,
        completed: 1,
        files: 7,
        failed: 0,
        held: 2,
        resources: [
            { model: "analysis", action: "created", id: "1" },
            { model: "component", action: "created", id: "2" },
            { model: "component", action: "created", id: "3" },
            { model: "component", action: "created", id: "4" },
            { model: "component", action: "created", id: "5" },
            { model: "sample", action: "created", id: "6" },
            { model: "analysis", action: "completed", id: "7" },
        ],
    };

    it("sets what was announced against what was written, and adds the files not attached", () => {
        const lines = compare(announced(COUNTS), report);
        expect(
            lines.map((l) => [l.key, l.announced, l.written, l.same]),
        ).toEqual([
            ["create", 3, 3, true],
            ["complete", 1, 1, true],
            ["components", 4, 4, true],
            ["samples", 5, 1, false],
            ["files", 9, 7, false],
            ["held", null, 2, false],
        ]);
        expect(lines[3].text).toBe("5 planned, 1 recorded");
        expect(lines[5].text).toBe("2");
        expect(lines[0].label).toBe("analyses created");
    });

    it("adds a failure line only when something failed and copes with no report", () => {
        const lines = compare(announced(COUNTS), {
            ...report,
            held: 0,
            failed: 2,
        });
        expect(lines.at(-1)).toMatchObject({ key: "failed", written: 2 });
        expect(compare(null, null)).toHaveLength(5);
    });
});

describe("canCreate", () => {
    it("allows a plan that creates or completes, or a stopped one with rows written", () => {
        expect(canCreate({ create: 1 })).toEqual({ ok: true });
        expect(canCreate({ complete: 1 })).toEqual({ ok: true });
        expect(canCreate({ written: 4 })).toEqual({ ok: true });
    });

    it("refuses a plan with nothing to write, blocked measurements apart", () => {
        expect(
            canCreate({
                create: 0,
                complete: 0,
                nothing: 3,
                blocked: 2,
                written: 0,
            }),
        ).toEqual({
            ok: false,
            reason: "nothing",
        });
        expect(canCreate(undefined)).toEqual({ ok: false, reason: "nothing" });
    });
});

describe("the state of the write", () => {
    const progress = { done: 2, total: 5, failed: 0, phase: null, percent: 40 };

    it("calls a review holding written rows stopped, and labels the button for it", () => {
        expect(isStopped("review", progress)).toBe(true);
        expect(isStopped("review", { ...progress, done: 0 })).toBe(false);
        expect(isStopped("writing", progress)).toBe(false);
        expect(createLabel(false)).toBe("Create");
        expect(createLabel(true)).toBe("Resume");
    });

    it("titles each state", () => {
        const title = (extra) => statusTitle({ phase: "review", ...extra });
        expect(title({})).toBe("Preview: nothing has been recorded yet");
        expect(title({ stopped: true })).toBe("Recording stopped");
        expect(title({ phase: "writing", writing: "rows" })).toBe(
            "Recording the analyses…",
        );
        expect(title({ phase: "writing", writing: "files" })).toBe(
            "Attaching the files…",
        );
        expect(title({ phase: "writing", stopRequested: true })).toBe(
            "Stopping after the current measurement…",
        );
        expect(title({ phase: "written" })).toBe("All measurements recorded");
        expect(title({ phase: "written", failed: true })).toBe(
            "Recording completed with errors",
        );
    });

    it("shows the files phase on the bar instead of a full count of analyses", () => {
        const rows = { ...progress, done: 5, percent: 100, phase: "rows" };
        expect(barOf(rows)).toEqual({
            line: "5 of 5 analyses",
            percent: "100%",
            width: "100%",
        });
        expect(barOf({ ...rows, phase: "files" })).toEqual({
            line: "Attaching the files…",
            percent: "",
            width: "100%",
        });
    });

    it("words the progress and the stop", () => {
        expect(progressLine(progress)).toBe("2 of 5 analyses");
        expect(progressLine({ done: 0, total: 1 })).toBe("0 of 1 analysis");
        expect(stoppedNote(progress, STOPPED_SENTENCE)).toBe(
            "Creation was stopped: 2 of 5 measurements recorded.",
        );
        expect(stoppedNote({ ...progress, failed: 1 }, STOPPED_SENTENCE)).toBe(
            "",
        );
        expect(stoppedNote({ ...progress, done: 5 }, STOPPED_SENTENCE)).toBe(
            "",
        );
    });
});

describe("visibilityText", () => {
    it("chooses the fixed sentence by the embargo option, computing nothing", () => {
        expect(visibilityText({ embargo: false })).toContain("drafts");
        expect(visibilityText({ embargo: false })).toContain(
            "visible to everyone",
        );
        expect(visibilityText(undefined)).toContain("drafts");
        const embargo = visibilityText({ embargo: true });
        expect(embargo).toContain("hidden from visitors");
        expect(embargo).toContain("imaging maps");
    });
});

describe("stateNote", () => {
    const run = (state, extra = {}) => ({
        state,
        rows: {},
        counts: { total: 3 },
        rowTotals: { total: 2, ready: 2 },
        ...extra,
    });

    it("sends a run that is not read yet to its data", () => {
        expect(stateNote(run("collecting"))).toEqual({
            text: "No file is read yet.",
            step: "ac-data",
        });
        expect(stateNote(run("preparing")).text).toBe(
            "The files are being read.",
        );
    });

    it("sends a review without a row to the data", () => {
        expect(
            stateNote(run("review", { rowTotals: { total: 0, ready: 0 } })),
        ).toEqual({
            text: "The campaign holds no measurement yet.",
            step: "ac-data",
        });
    });

    it("says an undoing run is being deleted and an undone one is gone, sending it to the document", () => {
        expect(stateNote(run("undoing"))).toEqual({
            text: "This campaign is being deleted.",
            step: null,
        });
        expect(stateNote(run("undone"))).toEqual({
            text: "This campaign has been deleted.",
            step: "ac-document",
        });
    });

    it("shows the step for a review with rows, a writing run and a written one", () => {
        expect(stateNote(run("review"))).toBeNull();
        expect(stateNote(run("writing"))).toBeNull();
        expect(stateNote(run("written"))).toBeNull();
        expect(stateNote(null)).toBeNull();
    });
});

describe("the history value and the step buttons", () => {
    it("keeps the run, the announced numbers and the start time, and reads them back", () => {
        const value = createValue(
            "r1",
            announced(COUNTS),
            "2026-12-03T10:00:00Z",
        );
        expect(value).toEqual({
            run_id: "r1",
            announced: announced(COUNTS),
            started_at: "2026-12-03T10:00:00Z",
        });
        expect(announcedOf(value)).toEqual(announced(COUNTS));
        expect(announcedOf(null)).toBeNull();
        expect(announcedOf({ run_id: "r1" })).toBeNull();
        expect(createValue("r1")).toEqual({
            run_id: "r1",
            announced: null,
            started_at: null,
        });
    });

    it("names the step a button goes to", () => {
        expect(goToLabel("ac-table")).toBe(
            "Go to the « Measurement table » step",
        );
        expect(goToLabel("ac-data")).toBe("Go to the « Data » step");
        expect(goToLabel("ac-image")).toBe("Go to the « Location » step");
        expect(goToLabel("ac-summary")).toBe("Go to the « Summary » step");
        expect(goToLabel("ac-document")).toBe("Go to the « Document » step");
        expect(goToLabel("ac-elsewhere")).toBe(
            "Go to the « ac-elsewhere » step",
        );
    });
});

describe("the short lines", () => {
    it("words the unchecked positions by count and the rows left to show", () => {
        expect(uncheckedText(1)).toBe(
            "1 position is verified against its image only when the campaign is created.",
        );
        expect(uncheckedText(4)).toContain("4 positions are verified");
        expect(moreText(250)).toBe("and 250 more");
    });

    it("keeps the first five codes of a blocker and the whole count", () => {
        const many = {
            rows: ["1", "2", "3", "4", "5", "6", "7"].map((id) =>
                planned(id, { blockers: ["conflict"] }),
            ),
            labels: { blockers: { conflict: "x" } },
        };
        const rows = many.rows.map((r) => ({
            id: r.row,
            cells: { code: { value: `C${r.row}` } },
        }));
        const [group] = blockerGroups(many, rows);
        expect(group.count).toBe(7);
        expect(group.codes).toEqual(["C1", "C2", "C3", "C4", "C5"]);
    });
});

describe("images in the plan", () => {
    it("adds the manifests, images and photos lines only when there are some", () => {
        const keys = (counts) => planMetrics(counts).map((l) => l.key);
        expect(keys({ create: 1 })).not.toContain("images");
        expect(
            planMetrics({ manifests: 2, images: 14, photos: 3 })
                .filter((l) =>
                    ["manifests", "images", "photos"].includes(l.key),
                )
                .map((l) => [l.key, l.value, l.label]),
        ).toEqual([
            ["manifests", 2, "image manifests to create"],
            ["images", 14, "images to publish"],
            ["photos", 3, "macro/micro views to attach"],
        ]);
    });

    it("words the public-at-creation line from the rows that publish images", () => {
        const rows = [
            { row: "a", images: 14, public_at_creation: true },
            { row: "b", images: 0, public_at_creation: false },
            { row: "c", images: 3, public_at_creation: true },
        ];
        const notice = publicNotice({ rows });
        expect(notice).toMatchObject({ rows: 2, images: 17 });
        expect(notice.text).toContain("17 images");
        expect(notice.text).toContain("2 analyses");
        expect(notice.text).toContain("embargo");
        expect(
            publicNotice({ rows: [{ images: 1, public_at_creation: true }] })
                .text,
        ).toContain("1 analysis");
    });

    it("says nothing when no row publishes an image", () => {
        expect(publicNotice({ rows: [{ images: 0 }] })).toBeNull();
        expect(publicNotice(null)).toBeNull();
    });

    it("names the images phase in the title and on the bar", () => {
        expect(statusTitle({ phase: "writing", writing: "images" })).toBe(
            "Publishing the images…",
        );
        expect(
            barOf({ done: 5, total: 5, percent: 100, phase: "images" }),
        ).toEqual({
            line: "Publishing the images…",
            percent: "",
            width: "100%",
        });
    });
});

describe("« Create » with blocked measurements", () => {
    const counts = { create: 54, complete: 2, blocked: 7 };

    it("keeps the plain label when no row is blocked", () => {
        expect(createLabel(false, { create: 3, blocked: 0 })).toBe("Create");
        expect(createLabel(false)).toBe("Create");
    });

    it("says how many analyses it writes and how many rows stay blocked", () => {
        expect(createLabel(false, counts)).toBe(
            "Create 56 analyses — 7 blocked measurements will not be recorded",
        );
        expect(createLabel(false, { create: 1, complete: 0, blocked: 1 })).toBe(
            "Create 1 analysis — 1 blocked measurement will not be recorded",
        );
    });

    it("keeps « Resume » for a stopped campaign", () => {
        expect(createLabel(true, counts)).toBe("Resume");
    });

    it("words the confirmation, null when nothing is blocked or the campaign resumes", () => {
        expect(createConfirmText(counts)).toContain("7 blocked measurements");
        expect(createConfirmText(counts)).toContain("56");
        expect(createConfirmText({ create: 3, blocked: 0 })).toBeNull();
    });

    it("words the confirmation in the singular for one other analysis", () => {
        expect(createConfirmText({ create: 1, blocked: 2 })).toBe(
            "2 blocked measurements will not be recorded. Create the other one anyway?",
        );
    });
});

describe("the blockers of a missing field", () => {
    const labels = {
        blockers: {
            code_missing: "No lab code.",
            technique_missing: "No technique.",
            date_missing: "No date.",
        },
    };
    const plan = {
        labels,
        rows: [
            { row: "a", blockers: ["date_missing"] },
            { row: "b", blockers: ["code_missing", "technique_missing"] },
            { row: "c", blockers: ["required_missing"] },
        ],
    };
    const groups = blockerGroups(plan, []);
    const step = (code) => groups.find((g) => g.code === code).step;

    it("sends a missing date to the Document step, the other fields to the table", () => {
        expect(step("date_missing")).toBe("ac-document");
        expect(step("code_missing")).toBe("ac-table");
        expect(step("technique_missing")).toBe("ac-table");
    });

    it("still sends the old combined blocker to the table", () => {
        expect(step("required_missing")).toBe("ac-table");
    });

    it("labels the button of the date blocker with the step it goes to", () => {
        expect(goToLabel(step("date_missing"))).toBe(
            "Go to the « Document » step",
        );
    });
});

describe("positionsLine", () => {
    it("names the count and the distinct pages of a row holding two or more positions", () => {
        expect(
            positionsLine({
                positions: 3,
                position_pages: ["f. 1r", "f. 1r", "f. 2v"],
            }),
        ).toBe("3 positions · f. 1r, f. 2v");
        expect(positionsLine({ positions: 2, position_pages: [] })).toBe(
            "2 positions",
        );
    });

    it("says nothing for one position, none or an old answer", () => {
        expect(positionsLine({ positions: 1, position_pages: ["f. 1r"] })).toBe(
            "",
        );
        expect(positionsLine({})).toBe("");
        expect(positionsLine(null)).toBe("");
    });

    it("rides on the row line", () => {
        const [line] = rowLines(
            { rows: [] },
            [
                {
                    id: "a",
                    state: "ready",
                    cells: {},
                    positions: 2,
                    position_pages: ["f. 1r"],
                },
            ],
            { language: "en" },
        );
        expect(line.positions).toBe("2 positions · f. 1r");
    });
});
