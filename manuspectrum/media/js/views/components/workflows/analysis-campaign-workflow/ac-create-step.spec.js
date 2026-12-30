import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mock: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/analysis-campaign-workflow/ac-create-step.htm",
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(
            /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
            (m, a, b) => a || b,
        );
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: { transaction_reverse: (id) => "/tx/" + id },
    },
}));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-create-step.htm",
    async () => ({ default: await tpl() }),
);

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import "./ac-create-step";

const URLS = {
    runs: "/runs",
    fields: "/fields",
    techniques: "/techniques",
    settings: "/settings",
    codes: "/codes",
    documents: "/documents",
};

const COUNTS = {
    create: 2,
    complete: 1,
    nothing: 1,
    blocked: 1,
    components: 2,
    samples: 1,
    zones: 3,
    zones_estimated: 0,
    zones_unchecked: 0,
    written: 0,
    files: 0,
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

const PLAN = () => ({
    counts: { ...COUNTS },
    warnings: [{ code: "names_shared", name: "Same name", rows: ["a", "b"] }],
    rows: [
        planned("a", { name: { en: "FORS 1", fr: "FORS 1" } }),
        planned("b", { name: { en: "FORS 1", fr: "FORS 1" } }),
        planned("c", {
            action: "complete",
            differences: [
                { field: "date", stored: "2026-02-11", yours: "2026-02-12" },
            ],
        }),
        planned("d", { action: "blocked", blockers: ["component_undecided"] }),
        planned("e", { action: "nothing" }),
    ],
    labels: {
        blockers: { component_undecided: "The component is not chosen." },
        warnings: { names_shared: "Several analyses will have the same name." },
    },
});

const ROWS = () =>
    ["a", "b", "c", "d", "e"].map((id) => ({
        id,
        state: "ready",
        cells: { code: { value: id.toUpperCase() + "_1" } },
    }));

let S;
let calls;
let fakeTimers;

const runBody = () => ({
    id: "r1",
    state: S.state,
    kind: "analyses",
    language: "en",
    options: S.options,
    rows: S.counts,
    phase: S.phase,
    build_failed: "",
});

const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => JSON.stringify(body),
});

const BUSY = {
    error: "busy",
    message: "The campaign is being processed: try again in a moment.",
};

const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    const path = url.split("?")[0];
    calls.push(method + " " + path);
    if (S.refuse && method === "POST" && S.refuse.url.test(path)) {
        return reply(S.refuse.status, S.refuse.body);
    }
    if (path === "/runs/r1") {
        return reply(200, {
            run: runBody(),
            counts: { measure: 3 },
            rows: { total: 5, ready: 5 },
            to_decide: 0,
        });
    }
    if (path === "/runs/r1/plan") {
        if (S.moveOnPlan) {
            S.state = "writing";
            S.phase = "rows";
        }
        return S.state === "review" ? reply(200, S.plan) : reply(409, BUSY);
    }
    if (path === "/runs/r1/rows") return reply(200, { rows: S.rows });
    if (method === "PATCH" && path === "/runs/r1/rows/a") {
        return reply(200, { row: S.rows[0] });
    }
    if (url.split("?")[0] === "/runs/r1/files") {
        return reply(200, {
            files: S.files,
            total: S.files.length,
            page: 1,
            pages: 1,
        });
    }
    if (path === "/runs/r1/files/decisions") {
        const body = JSON.parse(init.body);
        S.files = S.files.map((file) =>
            body.items.includes(file.id)
                ? body.action === "add"
                    ? { ...file, added: true, decision: "ready" }
                    : { ...file, decision: "aside" }
                : file,
        );
        return reply(200, { changed: body.items.length, skipped: [] });
    }
    if (path === "/runs/r1/write") {
        S.state = "writing";
        S.phase = "rows";
        return reply(202, runBody());
    }
    if (path === "/runs/r1/stop") {
        return reply(202, { state: "writing", stop_requested: true });
    }
    if (path === "/runs/r1/retry") {
        S.state = "writing";
        return reply(202, { ...runBody(), retried: { rows: 1, files: 0 } });
    }
    if (url === "/runs/r1/report?lang=en") {
        return reply(200, { state: "written", report: S.report });
    }
    throw new Error("unexpected " + method + " " + url);
};

const settle = async () => {
    for (let i = 0; i < 30; i += 1) {
        if (fakeTimers) await vi.advanceTimersByTimeAsync(0);
        else await new Promise((r) => setTimeout(r, 0));
    }
};

const mount = async (savedData = null, shared = null, alerts = null) => {
    const api = createCampaignApi({
        fetchImpl: async (url, init) => answer(url, init),
        csrfToken: () => "t",
        urls: URLS,
    });
    const runStore = shared || campaignStores(api);
    const form = {
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(savedData),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
        AlertViewModel: alerts ? alerts.AlertViewModel : undefined,
    };
    const pageVm = { alert: alerts ? alerts.show : vi.fn() };
    form.savedData.subscribe((value) =>
        form.setToWorkflowHistory("value", value),
    );
    const goToStep = vi.fn();
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-create-step params="form: form, goToStep: goToStep, runStore: runStore, pageVm: pageVm"></ac-create-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, goToStep, runStore, pageVm }, el);
    await settle();
    return { el, form, goToStep, runStore };
};

const button = (el, text) =>
    [...el.querySelectorAll("button")].find((b) =>
        b.textContent.includes(text),
    );
const click = async (el, text) => {
    button(el, text).click();
    await settle();
};
const posts = () => calls.filter((c) => c.startsWith("POST"));
const reads = (suffix) => calls.filter((c) => c === "GET /runs/r1" + suffix);

describe("check and create step", () => {
    let el;
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        calls = [];
        fakeTimers = false;
        S = {
            state: "review",
            phase: null,
            counts: { ready: 5 },
            options: { embargo: false },
            plan: PLAN(),
            rows: ROWS(),
            files: [],
            report: null,
            refuse: null,
            moveOnPlan: false,
        };
    });
    afterEach(() => {
        if (el) ko.removeNode(el);
        el = null;
        if (fakeTimers) vi.useRealTimers();
    });

    it("asks the dry run, the rows and the files again after another step wrote to the run", async () => {
        const first = await mount();
        await first.runStore("r1").api.setCell("r1", "a", "code", "A_2");
        ko.removeNode(first.el);
        calls.length = 0;
        ({ el } = await mount(null, first.runStore));
        expect(calls).toContain("GET /runs/r1/plan");
        expect(calls).toContain("GET /runs/r1/rows");
    });

    it("keeps what it read while no step wrote to the run", async () => {
        const first = await mount();
        ko.removeNode(first.el);
        calls.length = 0;
        ({ el } = await mount(null, first.runStore));
        expect(calls).not.toContain("GET /runs/r1/plan");
        expect(calls).not.toContain("GET /runs/r1/rows");
    });

    it("asks the run, the dry run and the rows once on entering, and shows the plan", async () => {
        ({ el } = await mount());
        expect(calls).toEqual([
            "GET /runs/r1",
            "GET /runs/r1/plan",
            "GET /runs/r1/rows",
        ]);
        expect(el.textContent).toContain(
            "Preview: nothing has been recorded yet",
        );
        expect(el.textContent).toContain("No existing value is overwritten");
        const metrics = [...el.querySelectorAll(".bbma-summary-metric")].map(
            (m) => m.textContent.replace(/\s+/g, " ").trim(),
        );
        expect(metrics[0]).toBe("2 analyses to create");
        expect(metrics[1]).toBe("1 analyses to complete");
        expect(metrics[3]).toBe("1 blocked measurements");
        expect(el.textContent).toContain(
            "Several analyses will have the same name.",
        );
        expect(el.textContent).toContain("Same name");
        expect(el.textContent).toContain("Differences from existing records");
        expect(el.textContent).toContain("2026-02-11");
        expect(el.textContent).toContain("2026-02-12");
        expect(el.textContent).toContain("drafts");
        const lines = [...el.querySelectorAll(".mf-run-items li")].map((li) =>
            li.textContent.replace(/\s+/g, " ").trim(),
        );
        expect(lines[0]).toContain("A_1");
        expect(lines[0]).toContain("will be created");
        expect(lines[3]).toContain("blocked");
    });

    it("names a blocker with its rows and goes to the step that settles it through the workflow", async () => {
        const { el: mounted, goToStep } = await mount();
        el = mounted;
        expect(el.textContent).toContain("The component is not chosen.");
        expect(el.textContent).toContain("D_1");
        await click(el, "Go to the « Measurement table » step");
        expect(goToStep).toHaveBeenCalledWith("ac-table");
    });

    it("says the images are readable under an embargo, from the option alone", async () => {
        S.options = { embargo: true };
        ({ el } = await mount());
        expect(el.textContent).toContain("hidden from visitors");
        expect(el.textContent).not.toContain("drafts");
    });

    it("says before the write that the images go online at once, embargo or not", async () => {
        S.options = { embargo: true };
        S.plan.counts.manifests = 1;
        S.plan.counts.images = 14;
        S.plan.rows[0].images = 14;
        S.plan.rows[0].public_at_creation = true;
        ({ el } = await mount());
        expect(el.textContent).toContain(
            "Published online when the campaign is created, with or without an embargo: 14 images of 1 analysis.",
        );
        const metrics = [...el.querySelectorAll(".bbma-summary-metric")].map(
            (m) => m.textContent.replace(/\s+/g, " ").trim(),
        );
        expect(metrics).toContain("1 image manifests to create");
        expect(metrics).toContain("14 images to publish");
    });

    it("keeps the line off when no row publishes an image", async () => {
        ({ el } = await mount());
        expect(el.textContent).not.toContain("Published online when");
    });

    it("names the images phase while the written rows wait for their images", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "writing";
        S.phase = "images";
        S.counts = { written: 5 };
        ({ el } = await mount({
            run_id: "r1",
            announced: null,
            started_at: null,
        }));
        expect(el.textContent).toContain("Publishing the images…");
        expect(el.textContent).not.toContain("5 of 5 analyses");
    });

    it("asks about the files an analysis already holds, answers by add, and asks the plan again", async () => {
        S.plan.counts.files = 2;
        S.files = [
            {
                id: "f1",
                name: "one.csv",
                cause: { code: "already_provided", label: "x" },
                decision: "pending",
                added: false,
            },
            {
                id: "f2",
                name: "two.csv",
                cause: { code: "already_provided", label: "x" },
                decision: "pending",
                added: false,
            },
        ];
        ({ el } = await mount());
        expect(calls).toContain("GET /runs/r1/files");
        expect(el.textContent).toContain(
            "2 files are already attached to their analysis",
        );
        expect(el.textContent).toContain("one.csv");
        calls = [];
        await click(el, "Attach them again");
        expect(calls).toEqual([
            "POST /runs/r1/files/decisions",
            "GET /runs/r1/plan",
            "GET /runs/r1/rows",
            "GET /runs/r1/files",
        ]);
        expect(el.textContent).not.toContain(
            "already attached to their analysis",
        );
        expect(button(el, "Create").disabled).toBe(false);
    });

    it("sets the held files aside with « Skip them »", async () => {
        S.plan.counts.files = 1;
        S.files = [
            {
                id: "f1",
                name: "one.csv",
                cause: { code: "already_provided", label: "x" },
                decision: "pending",
                added: false,
            },
        ];
        ({ el } = await mount());
        await click(el, "Skip them");
        expect(S.files[0].decision).toBe("aside");
        expect(el.textContent).not.toContain("already on its analysis");
    });

    it("posts one write for a double click and saves the announced numbers", async () => {
        const mounted = await mount();
        el = mounted.el;
        const create = button(el, "Create");
        create.click();
        create.click();
        await settle();
        expect(posts()).toEqual(["POST /runs/r1/write"]);
        expect(mounted.form.value()).toMatchObject({
            run_id: "r1",
            announced: {
                create: 2,
                complete: 1,
                components: 2,
                samples: 1,
                files: 0,
            },
        });
        expect(mounted.form.value().started_at).toBeTruthy();
        expect(mounted.form.setToWorkflowHistory).toHaveBeenCalledTimes(1);
        expect(el.textContent).toContain("Recording the analyses…");
        expect(el.querySelector(".progress-bar")).toBeTruthy();
    });

    it("follows a resumed writing run without asking the dry run, and reads the rows when the counts change", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "writing";
        S.phase = "rows";
        S.counts = { ready: 4, written: 1 };
        ({ el } = await mount({
            run_id: "r1",
            announced: null,
            started_at: null,
        }));
        expect(calls).not.toContain("GET /runs/r1/plan");
        expect(el.textContent).toContain("Recording the analyses…");
        expect(el.textContent).toContain("1 of 5 analyses");
        const rowReads = () => reads("/rows").length;
        const before = rowReads();
        await vi.advanceTimersByTimeAsync(2000);
        const same = rowReads();
        expect(same).toBe(before);
        S.counts = { ready: 3, written: 2 };
        await vi.advanceTimersByTimeAsync(2000);
        expect(rowReads()).toBe(same + 1);
        expect(el.textContent).toContain("2 of 5 analyses");
        expect(calls).not.toContain("GET /runs/r1/plan");
    });

    it("stops after the current row on request", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "writing";
        S.phase = "rows";
        S.counts = { ready: 4, written: 1 };
        ({ el } = await mount());
        await click(el, "Stop after the current measurement");
        expect(posts()).toEqual(["POST /runs/r1/stop"]);
        expect(el.textContent).toContain(
            "Stopping after the current measurement…",
        );
        expect(button(el, "Stop after the current measurement").disabled).toBe(
            true,
        );
    });

    it("offers « Resume » on a stopped run and asks the dry run for what is left", async () => {
        S.counts = { ready: 3, written: 2 };
        S.plan.counts.written = 2;
        ({ el } = await mount({
            run_id: "r1",
            announced: null,
            started_at: "2026-12-03T10:00:00Z",
        }));
        expect(calls).toContain("GET /runs/r1/plan");
        expect(el.textContent).toContain("Recording stopped");
        expect(el.textContent).toContain(
            "Creation was stopped: 2 of 5 measurements recorded.",
        );
        await click(el, "Resume");
        expect(posts()).toEqual(["POST /runs/r1/write"]);
    });

    it("refuses « Create » when nothing would be created and says why", async () => {
        S.plan.counts = { ...COUNTS, create: 0, complete: 0 };
        ({ el } = await mount());
        expect(button(el, "Create").disabled).toBe(true);
        expect(el.textContent).toContain("Nothing to create");
        button(el, "Create").click();
        await settle();
        expect(posts()).toEqual([]);
    });

    it("shows the server's sentence on a 409 busy write and reads the run again", async () => {
        S.refuse = { url: /\/write$/, status: 409, body: BUSY };
        ({ el } = await mount());
        calls = [];
        await click(el, "Create");
        expect(el.textContent).toContain("The campaign is being processed");
        expect(calls).toEqual(["POST /runs/r1/write", "GET /runs/r1"]);
        expect(button(el, "Create").disabled).toBe(false);
    });

    it("closes the sentence of a refused write with its Close button", async () => {
        S.refuse = { url: /\/write$/, status: 409, body: BUSY };
        ({ el } = await mount());
        await click(el, "Create");
        const alert = el.querySelector(".mf-alert");
        expect(alert.textContent).toContain("The campaign is being processed");
        alert.querySelector(".close").click();
        await settle();
        expect(alert.style.display).toBe("none");
        expect(alert.querySelector(".close")).toBeNull();
    });

    it("keeps « Create » refused once the server answered nothing_to_write", async () => {
        S.refuse = {
            url: /\/write$/,
            status: 409,
            body: {
                error: "nothing_to_write",
                message: "Nothing to write: no row is ready.",
            },
        };
        ({ el } = await mount());
        await click(el, "Create");
        expect(el.textContent).toContain("Nothing to write: no row is ready.");
        expect(button(el, "Create").disabled).toBe(true);
    });

    it("shows the server's sentence and reads the run again when the dry run answers 409", async () => {
        S.moveOnPlan = true;
        ({ el } = await mount());
        expect(calls.filter((c) => c === "GET /runs/r1")).toHaveLength(2);
        expect(el.textContent).toContain("The campaign is being processed");
        expect(el.textContent).toContain("Recording the analyses…");
        expect(el.querySelector(".bbma-summary-metric")).toBeNull();
    });

    it("sends a run that is not read yet to the data and never asks the dry run", async () => {
        S.state = "collecting";
        const mounted = await mount();
        el = mounted.el;
        expect(calls).toEqual(["GET /runs/r1"]);
        expect(el.textContent).toContain("No file is read yet.");
        await click(el, "Go to the « Data » step");
        expect(mounted.goToStep).toHaveBeenCalledWith("ac-data");
        expect(el.querySelector(".bbma-summary-metric")).toBeNull();
    });

    it("shows the announced against the written numbers once written, and goes to the summary", async () => {
        S.state = "written";
        S.counts = { written: 3 };
        S.report = {
            created: 2,
            completed: 1,
            files: 0,
            failed: 0,
            held: 0,
            resources: [
                { model: "analysis", action: "created", id: "1" },
                { model: "analysis", action: "created", id: "2" },
                { model: "sample", action: "created", id: "3" },
                { model: "component", action: "created", id: "4" },
            ],
        };
        const saved = {
            run_id: "r1",
            announced: {
                create: 2,
                complete: 1,
                components: 2,
                samples: 1,
                files: 0,
            },
            started_at: "2026-12-03T10:00:00Z",
        };
        const mounted = await mount(saved);
        el = mounted.el;
        expect(calls).not.toContain("GET /runs/r1/plan");
        expect(calls).toContain("GET /runs/r1/report");
        expect(el.textContent).toContain("All measurements recorded");
        expect(el.textContent).toContain("2 planned, 2 recorded");
        expect(el.textContent).toContain("2 planned, 1 recorded");
        expect(mounted.form.complete()).toBe(true);
        await click(el, "Go to the « Summary » step");
        expect(mounted.goToStep).toHaveBeenCalledWith("ac-summary");
    });

    it("retries the failures of a written run and keeps what was announced", async () => {
        S.state = "written";
        S.counts = { written: 2, failed: 1 };
        S.report = {
            created: 2,
            completed: 0,
            files: 0,
            failed: 1,
            held: 0,
            resources: [],
        };
        const saved = {
            run_id: "r1",
            announced: {
                create: 3,
                complete: 0,
                components: 0,
                samples: 0,
                files: 0,
            },
            started_at: "2026-12-03T10:00:00Z",
        };
        const mounted = await mount(saved);
        el = mounted.el;
        expect(el.textContent).toContain("Recording completed with errors");
        await click(el, "Retry failed measurements");
        expect(posts()).toEqual(["POST /runs/r1/retry"]);
        expect(mounted.form.value().announced).toEqual(saved.announced);
        expect(mounted.form.value().started_at).not.toBe(saved.started_at);
    });

    it("says an undone run is deleted and sends it to the document", async () => {
        S.state = "undone";
        const mounted = await mount();
        el = mounted.el;
        expect(calls).toEqual(["GET /runs/r1"]);
        expect(el.textContent).toContain("This campaign has been deleted.");
        await click(el, "Go to the « Document » step");
        expect(mounted.goToStep).toHaveBeenCalledWith("ac-document");
    });

    it("follows a run being deleted until it is deleted", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "undoing";
        S.counts = { undone: 1, written: 3 };
        ({ el } = await mount());
        expect(el.textContent).toContain("This campaign is being deleted.");
        const before = reads("").length;
        await vi.advanceTimersByTimeAsync(2000);
        expect(reads("").length).toBeGreaterThan(before);
        S.state = "undone";
        await vi.advanceTimersByTimeAsync(2000);
        expect(el.textContent).toContain("This campaign has been deleted.");
        const after = reads("").length;
        await vi.advanceTimersByTimeAsync(6000);
        expect(reads("").length).toBe(after);
    });

    it("says the delete stopped on failures once its counts stop moving, and goes on following it", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "undoing";
        S.counts = { undone: 1, written: 3, failed: 2 };
        S.report = { removed: {}, kept: [], failed: 2 };
        ({ el } = await mount());
        await vi.advanceTimersByTimeAsync(2000);
        expect(el.textContent).toContain(
            "Some items could not be removed. The campaign is kept: use « Delete » again to retry.",
        );
        const reports = () => calls.filter((c) => c.endsWith("/report")).length;
        const polled = reads("").length;
        await vi.advanceTimersByTimeAsync(6000);
        expect(reads("").length).toBeGreaterThan(polled);
        expect(reports()).toBe(1);
    });

    it("does not read the report while the counts of a delete still move", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "undoing";
        S.counts = { undone: 1, written: 3 };
        S.report = { removed: {}, kept: [], failed: 2 };
        ({ el } = await mount());
        S.counts = { undone: 2, written: 2 };
        await vi.advanceTimersByTimeAsync(2000);
        S.counts = { undone: 3, written: 1 };
        await vi.advanceTimersByTimeAsync(2000);
        expect(calls).not.toContain("GET /runs/r1/report");
        expect(el.textContent).not.toContain("could not be removed");
        await vi.advanceTimersByTimeAsync(4000);
        expect(calls).toContain("GET /runs/r1/report");
        expect(el.textContent).toContain("could not be removed");
    });

    it("lists the first hundred rows and the rest on request", async () => {
        S.rows = Array.from({ length: 130 }, (_, i) => ({
            id: `r${i}`,
            state: "ready",
            cells: { code: { value: `C${i}` } },
        }));
        S.plan.rows = [];
        ({ el } = await mount());
        expect(el.querySelectorAll(".mf-run-items li")).toHaveLength(100);
        await click(el, "and 30 more");
        expect(el.querySelectorAll(".mf-run-items li")).toHaveLength(130);
    });

    it("unmounts cleanly and stops following the run", async () => {
        vi.useFakeTimers();
        fakeTimers = true;
        S.state = "writing";
        S.phase = "rows";
        S.counts = { ready: 4, written: 1 };
        const mounted = await mount();
        const before = calls.length;
        ko.cleanNode(mounted.el);
        ko.removeNode(mounted.el);
        await vi.advanceTimersByTimeAsync(6000);
        expect(calls.length).toBe(before);
        el = null;
    });

    describe("« Create » with blocked measurements", () => {
        const fakeAlerts = () => {
            const shown = [];
            return {
                shown,
                show: (alert) => shown.push(alert),
                AlertViewModel: function (type, title, text, cancel, ok) {
                    Object.assign(this, { type, title, text, cancel, ok });
                    this.close = () => {};
                },
            };
        };

        it("says the counts on the button and asks before writing", async () => {
            const alerts = fakeAlerts();
            ({ el } = await mount(null, null, alerts));
            const create = button(el, "Create 3 analyses");
            expect(create.textContent).toContain(
                "1 blocked measurement will not be recorded",
            );
            create.click();
            await settle();
            expect(posts()).toEqual([]);
            expect(alerts.shown).toHaveLength(1);
            alerts.shown[0].ok();
            await settle();
            expect(posts()).toEqual(["POST /runs/r1/write"]);
        });

        it("writes nothing when the question is cancelled", async () => {
            const alerts = fakeAlerts();
            ({ el } = await mount(null, null, alerts));
            button(el, "Create 3 analyses").click();
            await settle();
            alerts.shown[0].cancel();
            await settle();
            expect(posts()).toEqual([]);
        });

        it("writes at once, with no question, when no row is blocked", async () => {
            S.plan.counts = { ...COUNTS, blocked: 0 };
            const alerts = fakeAlerts();
            ({ el } = await mount(null, null, alerts));
            await click(el, "Create");
            expect(alerts.shown).toHaveLength(0);
            expect(posts()).toEqual(["POST /runs/r1/write"]);
        });

        it("sends a missing date to the Document step", async () => {
            S.plan.rows[3] = planned("d", {
                action: "blocked",
                blockers: ["date_missing"],
            });
            S.plan.labels.blockers.date_missing = "No date.";
            ({ el } = await mount());
            const go = button(el, "Go to the « Document » step");
            expect(go).toBeDefined();
        });
    });
});
