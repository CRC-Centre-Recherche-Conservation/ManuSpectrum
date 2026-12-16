import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        urls: {
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            analysis_runs: "/api/analysis-batches/runs",
            analysis_fields: "/api/analysis-batches/fields",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
            manifest_manager: "/en/image-service-manager",
            analysis_document_image: (id) =>
                `/api/analysis-batches/documents/${id}/image`,
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn(() => "cookie") } }));

import arches from "arches";

import { ApiError } from "../measurement-files/api";
import { campaignUrls, createCampaignApi, flat } from "./api";

const RUNS = "/api/analysis-batches/runs";

const json = (body, status = 200) =>
    new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });

const make = (...responses) => {
    const fetchImpl = vi.fn();
    for (const r of responses) fetchImpl.mockResolvedValueOnce(r);
    const api = createCampaignApi({
        fetchImpl,
        csrfToken: () => "tok",
        transactionReverseUrl: (id) => `/transaction/${id}/reverse`,
    });
    return { api, fetchImpl };
};

const sent = (fetchImpl, n = 0) => {
    const [url, init] = fetchImpl.mock.calls[n];
    return {
        url,
        method: init.method,
        body: init.body && JSON.parse(init.body),
        csrf: init.headers["X-CSRFToken"],
    };
};

const failure = async (promise) => {
    try {
        await promise;
    } catch (error) {
        return error;
    }
    throw new Error("expected a rejection");
};

const RUN = {
    id: "r1",
    state: "review",
    kind: "analyses",
    document_id: "d",
    project_id: null,
    language: "fr",
    options: {},
    build_failed: "",
    build_failed_label: null,
    rows: { ready: 2, written: 1 },
    phase: null,
};

describe("flat: one function for every envelope the server uses", () => {
    const cases = [
        [
            "GET run",
            {
                run: RUN,
                counts: {
                    measure: 3,
                    image: 2,
                    table: 1,
                    annotations: 0,
                    set_aside: 4,
                },
                rows: { total: 5, ready: 2 },
                to_decide: 3,
            },
            {
                ...RUN,
                counts: {
                    measure: 3,
                    image: 2,
                    table: 1,
                    annotations: 0,
                    set_aside: 4,
                    total: 6,
                },
                rowTotals: { total: 5, ready: 2 },
                toDecide: 3,
            },
        ],
        [
            "GET run with limits",
            {
                run: RUN,
                counts: {
                    measure: 0,
                    image: 0,
                    table: 0,
                    annotations: 0,
                    set_aside: 0,
                },
                rows: { total: 0, ready: 0 },
                to_decide: 0,
                limits: { image_bytes: 10, table_bytes: 5 },
            },
            {
                ...RUN,
                counts: {
                    measure: 0,
                    image: 0,
                    table: 0,
                    annotations: 0,
                    set_aside: 0,
                    total: 0,
                },
                rowTotals: { total: 0, ready: 0 },
                toDecide: 0,
                limits: { image_bytes: 10, table_bytes: 5 },
            },
        ],
        ["POST runs, PATCH options: {run}", { run: RUN }, { ...RUN }],
        ["POST write: the run itself", RUN, { ...RUN }],
        [
            "POST retry: the run and what was put back",
            { ...RUN, retried: { rows: 2, files: 0 } },
            { ...RUN, retried: { rows: 2, files: 0 } },
        ],
        ["POST undo, already undone", { state: "undone" }, { state: "undone" }],
        [
            "POST undo, undoing again",
            { state: "undoing", retried: { rows: 1 } },
            { state: "undoing", retried: { rows: 1 } },
        ],
    ];

    it.each(cases)("%s", (_name, answer, expected) => {
        expect(flat(answer)).toEqual(expected);
    });

    it("keeps the per-state row counts of the run apart from the totals", () => {
        const out = flat({
            run: RUN,
            counts: { measure: 1 },
            rows: { total: 9, ready: 9 },
            to_decide: 0,
        });
        expect(out.rows).toEqual({ ready: 2, written: 1 });
        expect(out.rowTotals).toEqual({ total: 9, ready: 9 });
    });

    it("lets the reading progress through, null once the reading is over", () => {
        const progress = { queued: 1, prepared: 2, total: 3 };
        expect(flat({ run: RUN, progress }).progress).toEqual(progress);
        expect(flat({ run: RUN, progress: null }).progress).toBeNull();
        expect("progress" in flat({ run: RUN })).toBe(false);
    });

    it("leaves a body that is not an object as it is", () => {
        expect(flat(null)).toBeNull();
        expect(flat(undefined)).toBeUndefined();
    });

    it("does not mutate the answer", () => {
        const answer = { run: { ...RUN }, counts: { measure: 1 }, rows: {} };
        const copy = JSON.parse(JSON.stringify(answer));
        flat(answer);
        expect(answer).toEqual(copy);
    });
});

describe("urls", () => {
    it("the campaign bases and the two shared measurement ones come from the page", () => {
        expect(campaignUrls()).toEqual({
            runs: RUNS,
            fields: "/api/analysis-batches/fields",
            techniques: "/api/analysis-batches/techniques",
            settings: "/api/analysis-batches/settings",
            documentImage: expect.any(Function),
            codes: "/api/measurement-files/codes",
            documents: "/api/measurement-files/documents",
        });
    });

    it("a page without an entry throws a named error", () => {
        expect(() => campaignUrls({})).toThrow(/analysis_runs/);
        expect(() =>
            campaignUrls({
                analysis_runs: "/r",
                analysis_fields: "/f",
                analysis_techniques: "/t",
            }),
        ).toThrow(/analysis_settings/);
    });
});

describe("the campaign's own routes", () => {
    it("createRun posts workflow, document, project, language and options", async () => {
        const { api, fetchImpl } = make(json({ run: RUN }, 201));
        const out = await api.createRun({
            workflowId: "w",
            documentId: "d",
            projectId: "p",
            language: "fr",
            options: { embargo: true },
        });
        expect(out).toEqual(RUN);
        expect(sent(fetchImpl)).toEqual({
            url: RUNS,
            method: "POST",
            csrf: "tok",
            body: {
                workflow_id: "w",
                document_id: "d",
                project_id: "p",
                language: "fr",
                options: { embargo: true },
            },
        });
    });

    it("createRun without options or project sends none", async () => {
        const { api, fetchImpl } = make(json({ run: RUN }));
        await api.createRun({
            workflowId: "w",
            documentId: "d",
            language: "en",
        });
        expect(sent(fetchImpl).body).toEqual({
            workflow_id: "w",
            document_id: "d",
            project_id: null,
            language: "en",
        });
    });

    it("run reads the envelope flat and asks for limits on request", async () => {
        const { api, fetchImpl } = make(
            json({
                run: RUN,
                counts: { measure: 2 },
                rows: { total: 1, ready: 1 },
                to_decide: 0,
                limits: { table_bytes: 1 },
            }),
        );
        const out = await api.run("r1", { with: ["limits"] });
        expect(sent(fetchImpl).url).toBe(`${RUNS}/r1?with=limits`);
        expect(out.counts.total).toBe(2);
        expect(out.limits).toEqual({ table_bytes: 1 });
        expect(out.state).toBe("review");
    });

    it("run without extras has no query", async () => {
        const { api, fetchImpl } = make(json({ run: RUN }));
        await api.run("r1");
        expect(sent(fetchImpl).url).toBe(`${RUNS}/r1`);
    });

    it("setOptions patches the options and answers the flat run", async () => {
        const { api, fetchImpl } = make(json({ run: RUN }));
        const out = await api.setOptions("r1", { date_start: "2025-01-02" });
        expect(sent(fetchImpl)).toEqual({
            url: `${RUNS}/r1/options`,
            method: "PATCH",
            csrf: "tok",
            body: { date_start: "2025-01-02" },
        });
        expect(out).toEqual(RUN);
    });

    it("listFiles pages and filters", async () => {
        const answer = { files: [], total: 0, page: 2, pages: 2 };
        const { api, fetchImpl } = make(
            json(answer),
            json(answer),
            json(answer),
            json(answer),
            json(answer),
        );
        await api.listFiles("r1");
        await api.listFiles("r1", { page: 2 });
        await api.listFiles("r1", { row: "x" });
        await api.listFiles("r1", { unplaced: true });
        await api.listFiles("r1", { aside: true, page: 3 });
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            `${RUNS}/r1/files`,
            `${RUNS}/r1/files?page=2`,
            `${RUNS}/r1/files?row=x`,
            `${RUNS}/r1/files?unplaced=1`,
            `${RUNS}/r1/files?page=3&aside=1`,
        ]);
        expect(sent(fetchImpl).method).toBe("GET");
    });

    it("allFiles reads every page of a filter", async () => {
        const { api, fetchImpl } = make(
            json({ files: [{ id: "a" }], total: 3, page: 1, pages: 3 }),
            json({ files: [{ id: "b" }], total: 3, page: 2, pages: 3 }),
            json({ files: [{ id: "c" }], total: 3, page: 3, pages: 3 }),
        );
        const files = await api.allFiles("r1", { aside: true });
        expect(files.map((f) => f.id)).toEqual(["a", "b", "c"]);
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            `${RUNS}/r1/files?aside=1`,
            `${RUNS}/r1/files?page=2&aside=1`,
            `${RUNS}/r1/files?page=3&aside=1`,
        ]);
    });

    it("decideFiles posts items, action and the config of a display", async () => {
        const { api, fetchImpl } = make(
            json({ changed: 1, skipped: [] }),
            json({ changed: 1, skipped: [] }),
        );
        await api.decideFiles("r1", "display", ["i1", "i2"], "cfg");
        await api.decideFiles("r1", "keep", ["i1"]);
        expect(sent(fetchImpl, 0)).toEqual({
            url: `${RUNS}/r1/files/decisions`,
            method: "POST",
            csrf: "tok",
            body: { items: ["i1", "i2"], action: "display", config: "cfg" },
        });
        expect(sent(fetchImpl, 1).body).toEqual({
            items: ["i1"],
            action: "keep",
        });
    });

    it("imageUrl is the preview route of an image at a width, never a fetch", () => {
        const { api, fetchImpl } = make();
        expect(api.imageUrl("r1", "i1", 256)).toBe(
            `${RUNS}/r1/files/i1/image?w=256`,
        );
        expect(api.imageUrl("r1", "i1")).toBe(
            `${RUNS}/r1/files/i1/image?w=256`,
        );
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    it("preview reads the file route of the campaign", async () => {
        const { api, fetchImpl } = make(json({ csv: "" }));
        await api.preview("r1", "i1");
        expect(sent(fetchImpl)).toMatchObject({
            url: `${RUNS}/r1/files/i1/preview`,
            method: "GET",
        });
    });

    it("rows, row (with claims), addRow, setCell, setCells, deleteRow", async () => {
        const { api, fetchImpl } = make(
            json({ rows: [] }),
            json({ rows: [{ id: "w" }] }),
            json({ row: { id: "n" } }, 201),
            json({ row: { id: "w" } }),
            json({ rows: [] }),
            new Response(null, { status: 204 }),
        );
        await api.rows("r1");
        await api.row("r1", "w");
        await api.addRow("r1", "imaging");
        await api.setCell("r1", "w", "folio", "12r");
        await api.setCells("r1", ["a", "b"], "date", null);
        expect(await api.deleteRow("r1", "w")).toBeNull();
        const calls = fetchImpl.mock.calls.map((_c, n) => sent(fetchImpl, n));
        expect(calls.map((c) => [c.method, c.url])).toEqual([
            ["GET", `${RUNS}/r1/rows?lang=en`],
            ["GET", `${RUNS}/r1/rows?row=w&claims=1&lang=en`],
            ["POST", `${RUNS}/r1/rows?lang=en`],
            ["PATCH", `${RUNS}/r1/rows/w?lang=en`],
            ["PATCH", `${RUNS}/r1/rows?lang=en`],
            ["DELETE", `${RUNS}/r1/rows/w`],
        ]);
        expect(calls[2].body).toEqual({ kind: "imaging" });
        expect(calls[3].body).toEqual({ field: "folio", value: "12r" });
        expect(calls[4].body).toEqual({
            rows: ["a", "b"],
            field: "date",
            value: null,
        });
    });

    it("addRow without a kind posts an empty body", async () => {
        const { api, fetchImpl } = make(json({ row: {} }, 201));
        await api.addRow("r1");
        expect(sent(fetchImpl).body).toEqual({});
    });

    it("a 204 on deleteRow and forgetSetting resolves", async () => {
        const { api } = make(
            new Response(null, { status: 204 }),
            new Response(null, { status: 204 }),
        );
        expect(await api.deleteRow("r1", "w")).toBeNull();
        expect(await api.forgetSetting("column", "a b")).toBeNull();
    });

    it("toDecide, tables, targets, plan, report are reads", async () => {
        const { api, fetchImpl } = make(
            json({ items: [] }),
            json({ tables: [] }),
            json({ components: [] }),
            json({ counts: {} }),
            json({ state: "written", report: {} }),
        );
        await api.toDecide("r1");
        await api.tables("r1");
        await api.targets("r1");
        await api.plan("r1");
        await api.report("r1");
        expect(
            fetchImpl.mock.calls.map((_c, n) => {
                const s = sent(fetchImpl, n);
                return [s.method, s.url];
            }),
        ).toEqual([
            ["GET", `${RUNS}/r1/to-decide?lang=en`],
            ["GET", `${RUNS}/r1/tables`],
            ["GET", `${RUNS}/r1/targets`],
            ["GET", `${RUNS}/r1/plan?lang=en`],
            ["GET", `${RUNS}/r1/report?lang=en`],
        ]);
    });

    it("pages reads the Document's pages of the run, place posts one value per row", async () => {
        const { api, fetchImpl } = make(
            json({ manifest: null, viewer_manifest: null, pages: [] }),
            json({ rows: [{ id: "w" }] }),
        );
        const answer = await api.pages("r1");
        const items = [
            { row: "a", position: { shape: "none" } },
            { row: "b", position: null },
            { row: "c", position: null, confirm: true },
        ];
        expect(await api.place("r1", items)).toEqual({ rows: [{ id: "w" }] });
        expect(answer.pages).toEqual([]);
        expect(sent(fetchImpl, 0)).toMatchObject({
            method: "GET",
            url: `${RUNS}/r1/pages`,
        });
        expect(sent(fetchImpl, 1)).toMatchObject({
            method: "POST",
            url: `${RUNS}/r1/placements?lang=en`,
            body: { items },
            csrf: "tok",
        });
    });

    it("documentImage reads the image state of a document through the page's address", async () => {
        const { api, fetchImpl } = make(json({ state: "none", views: null }));
        expect(await api.documentImage("d1")).toEqual({
            state: "none",
            views: null,
        });
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/analysis-batches/documents/d1/image",
        );
    });

    it("documentManifest reads the state, attachManifest posts the address, sendManifestForm posts a form to Arches' manifest route", async () => {
        const { api, fetchImpl } = make(
            json({ state: "none", manifest: null, views: null }),
            json({ state: "attached", manifest: "/manifest/m", views: 2 }),
            json({ url: "/manifest/m" }),
        );
        expect((await api.documentManifest("r1")).state).toBe("none");
        await api.attachManifest("r1", { url: "https://example.test/m.json" });
        const form = new FormData();
        form.append("operation", "create");
        expect(await api.sendManifestForm(form)).toEqual({
            url: "/manifest/m",
        });
        expect(sent(fetchImpl, 0)).toMatchObject({
            method: "GET",
            url: `${RUNS}/r1/document-manifest`,
        });
        expect(sent(fetchImpl, 1)).toMatchObject({
            method: "POST",
            url: `${RUNS}/r1/document-manifest`,
            body: { url: "https://example.test/m.json" },
            csrf: "tok",
        });
        const [url, init] = fetchImpl.mock.calls[2];
        expect(url).toBe("/en/image-service-manager");
        expect(init.method).toBe("POST");
        expect(init.body).toBe(form);
        expect(init.headers["X-CSRFToken"]).toBe("tok");
        expect(init.headers["Content-Type"]).toBeUndefined();
    });

    it("place sends the component zones to check beside the items, and only when there are some", async () => {
        const { api, fetchImpl } = make(
            json({ rows: [], confirmed_zones: ["2r|initial"] }),
            json({ rows: [] }),
        );
        await api.place("r1", [], { "2r|initial": true });
        await api.place("r1", [{ row: "a", confirm: true }], {});
        expect(sent(fetchImpl, 0).body).toEqual({
            items: [],
            zones: { "2r|initial": true },
        });
        expect(sent(fetchImpl, 1).body).toEqual({
            items: [{ row: "a", confirm: true }],
        });
    });

    it("report names the page language so the names are read in it", async () => {
        const { api, fetchImpl } = make(json({ state: "written", report: {} }));
        arches.activeLanguage = "fr";
        try {
            await api.report("r1");
        } finally {
            arches.activeLanguage = "en";
        }
        expect(sent(fetchImpl, 0).url).toBe(`${RUNS}/r1/report?lang=fr`);
    });

    it("the decision lists name the page language so they are worded and ordered in it", async () => {
        const { api, fetchImpl } = make(
            json({ items: [] }),
            json({ items: [] }),
            json({ items: [] }),
        );
        arches.activeLanguage = "fr";
        try {
            await api.toDecide("r1");
            await api.decide("r1", { kind: "conflict", key: "k" });
            await api.techniques("xrf");
        } finally {
            arches.activeLanguage = "en";
        }
        expect(
            fetchImpl.mock.calls.map((_c, n) => sent(fetchImpl, n).url),
        ).toEqual([
            `${RUNS}/r1/to-decide?lang=fr`,
            `${RUNS}/r1/decisions?lang=fr`,
            "/api/analysis-batches/techniques?family=xrf&lang=fr",
        ]);
    });

    it("the answers worded for the screen name the page language", async () => {
        const { api, fetchImpl } = make(
            json({ rows: [] }),
            json({ blockers: [] }),
            json(RUN, 202),
        );
        arches.activeLanguage = "fr";
        try {
            await api.rows("r1");
            await api.plan("r1");
            await api.write("r1");
        } finally {
            arches.activeLanguage = "en";
        }
        expect(
            fetchImpl.mock.calls.map((_c, n) => sent(fetchImpl, n).url),
        ).toEqual([
            `${RUNS}/r1/rows?lang=fr`,
            `${RUNS}/r1/plan?lang=fr`,
            `${RUNS}/r1/write?lang=fr`,
        ]);
    });

    it("decide posts a grouping without a key", async () => {
        const { api, fetchImpl } = make(json({ rows: [] }), json({ rows: [] }));
        await api.decide("r1", {
            kind: "group",
            action: "join",
            value: { rows: ["a", "b"] },
        });
        await api.decide("r1", {
            kind: "group",
            action: "separate",
            value: { row: "a" },
        });
        expect(sent(fetchImpl, 0).body).toEqual({
            kind: "group",
            action: "join",
            value: { rows: ["a", "b"] },
        });
        expect(sent(fetchImpl, 1).body).toEqual({
            kind: "group",
            action: "separate",
            value: { row: "a" },
        });
    });

    it("decide posts the forget of a grouping with the row and no action", async () => {
        const { api, fetchImpl } = make(json({ rows: [] }));
        await api.decide("r1", {
            kind: "group",
            forget: true,
            value: { row: "a" },
        });
        expect(sent(fetchImpl, 0).body).toEqual({
            kind: "group",
            value: { row: "a" },
            forget: true,
        });
    });

    it("decide sends remember only when it is true", async () => {
        const { api, fetchImpl } = make(
            json({ items: [] }),
            json({ items: [] }),
            json({ items: [] }),
        );
        const body = { kind: "conflict", key: "k", action: "keep" };
        await api.decide("r1", { ...body, remember: true });
        await api.decide("r1", { ...body, remember: false });
        await api.decide("r1", body);
        expect(sent(fetchImpl, 0).body).toEqual({ ...body, remember: true });
        expect(sent(fetchImpl, 1).body).toEqual(body);
        expect(sent(fetchImpl, 2).body).toEqual(body);
    });

    it("decide removes an answer with forget and no action", async () => {
        const { api, fetchImpl } = make(json({ items: [] }));
        await api.decide("r1", { kind: "conflict", key: "date", forget: true });
        expect(sent(fetchImpl, 0).body).toEqual({
            kind: "conflict",
            key: "date",
            forget: true,
        });
    });

    it("decide posts kind, key, action and a value only when given", async () => {
        const { api, fetchImpl } = make(
            json({ items: [] }),
            json({ items: [] }),
        );
        await api.decide("r1", {
            kind: "naming_rule",
            key: "k",
            action: "confirm",
        });
        await api.decide("r1", {
            kind: "table_header",
            key: "t.csv",
            action: "set",
            value: "3",
        });
        expect(sent(fetchImpl, 0)).toEqual({
            url: `${RUNS}/r1/decisions?lang=en`,
            method: "POST",
            csrf: "tok",
            body: { kind: "naming_rule", key: "k", action: "confirm" },
        });
        expect(sent(fetchImpl, 1).body).toEqual({
            kind: "table_header",
            key: "t.csv",
            action: "set",
            value: "3",
        });
    });

    it("publish posts, reportCsvUrl only builds the URL", async () => {
        const { api, fetchImpl } = make(json({ published: 1, left: 0 }));
        await api.publish("r1");
        expect(sent(fetchImpl)).toMatchObject({
            url: `${RUNS}/r1/publish`,
            method: "POST",
        });
        expect(api.reportCsvUrl("r1")).toBe(`${RUNS}/r1/report?format=csv`);
        expect(fetchImpl).toHaveBeenCalledTimes(1);
    });

    it("workbookUrl only builds the URL of the table to fill in", () => {
        const { api, fetchImpl } = make(json({}));
        expect(api.workbookUrl("r1")).toBe(`${RUNS}/r1/workbook`);
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    it("techniques asks for a family, settings reads, forgetSetting deletes by kind and key", async () => {
        const { api, fetchImpl } = make(
            json({ items: [] }),
            json({ column: {}, word: {}, priority: {} }),
            new Response(null, { status: 204 }),
        );
        await api.techniques("xrf");
        await api.settings();
        await api.forgetSetting("word", "a/b c");
        expect(
            fetchImpl.mock.calls.map((_c, n) => {
                const s = sent(fetchImpl, n);
                return [s.method, s.url];
            }),
        ).toEqual([
            ["GET", "/api/analysis-batches/techniques?family=xrf&lang=en"],
            ["GET", "/api/analysis-batches/settings"],
            ["DELETE", "/api/analysis-batches/settings/word/a/b%20c"],
        ]);
    });
});

describe("the routes taken from the measurement client", () => {
    it("write, retry and undo answer the flat run", async () => {
        const { api, fetchImpl } = make(
            json(RUN, 202),
            json({ ...RUN, retried: { rows: 1, files: 0 } }, 202),
            json({ state: "undone" }),
        );
        expect(await api.write("r1")).toEqual(RUN);
        expect((await api.retry("r1")).retried).toEqual({ rows: 1, files: 0 });
        expect(await api.undo("r1")).toEqual({ state: "undone" });
        expect(
            fetchImpl.mock.calls.map((_c, n) => {
                const s = sent(fetchImpl, n);
                return [s.method, s.url, s.csrf];
            }),
        ).toEqual([
            ["POST", `${RUNS}/r1/write?lang=en`, "tok"],
            ["POST", `${RUNS}/r1/retry`, "tok"],
            ["POST", `${RUNS}/r1/undo`, "tok"],
        ]);
    });

    it("prepare, stop, uploadFiles go to the campaign run", async () => {
        const { api, fetchImpl } = make(
            json({ state: "preparing" }, 202),
            json({ state: "writing", stop_requested: true }, 202),
            json({ accepted: [], rejected: [], counts: {} }),
            json({ accepted: [], rejected: [], counts: {} }),
            json({ accepted: [], rejected: [], counts: {} }),
        );
        await api.prepare("r1");
        await api.stop("r1");
        await api.uploadFiles("r1", [
            { file: new File(["x"], "a.csv"), path: "" },
        ]);
        await api.uploadFiles(
            "r1",
            [{ file: new File(["x"], "z.zip"), path: "" }],
            {
                zip: true,
            },
        );
        await api.uploadFiles(
            "r1",
            [{ file: new File(["x"], "i.tif"), path: "" }],
            {
                alone: true,
            },
        );
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            `${RUNS}/r1/prepare`,
            `${RUNS}/r1/stop`,
            `${RUNS}/r1/files`,
            `${RUNS}/r1/files?zip=1`,
            `${RUNS}/r1/files?alone=1`,
        ]);
    });

    it("codes, documents and the status of a document use the shared measurement routes", async () => {
        const { api, fetchImpl } = make(
            json({}),
            json({}),
            json({}),
            json({}),
            json({}),
        );
        await api.codes();
        await api.saveCode("c", "xrf");
        await api.deleteCode("a b");
        await api.documents({ project: "p", q: "x", holding: "any" });
        await api.documentStatus("d", { project: "p" });
        expect(
            fetchImpl.mock.calls.map((_c, n) => {
                const s = sent(fetchImpl, n);
                return [s.method, s.url];
            }),
        ).toEqual([
            ["GET", "/api/measurement-files/codes"],
            ["POST", "/api/measurement-files/codes"],
            ["DELETE", "/api/measurement-files/codes?code=a%20b"],
            [
                "GET",
                "/api/measurement-files/documents?project=p&q=x&holding=any",
            ],
            ["GET", "/api/measurement-files/documents/d/status?project=p"],
        ]);
    });

    it("fields reads the campaign's route and forgetWorkflow reverses the transaction", async () => {
        const { api, fetchImpl } = make(json({ project: {} }), json({}));
        await api.fields();
        await api.forgetWorkflow("w1");
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            "/api/analysis-batches/fields",
            "/transaction/w1/reverse",
        ]);
    });
});

describe("errors", () => {
    it("409 busy carries the server's text", async () => {
        const { api } = make(
            json({ error: "busy", message: "Wait a moment." }, 409),
        );
        const error = await failure(api.plan("r1"));
        expect(error).toBeInstanceOf(ApiError);
        expect([error.status, error.reason, error.message]).toEqual([
            409,
            "busy",
            "Wait a moment.",
        ]);
    });

    it("a bodyless 404 is gone, on a row and on a run", async () => {
        const { api } = make(
            new Response("", { status: 404 }),
            new Response("", { status: 404 }),
        );
        expect(
            (await failure(api.setCell("r1", "w", "code", "x"))).reason,
        ).toBe("gone");
        expect((await failure(api.run("r1"))).reason).toBe("gone");
    });

    it("the error codes of the campaign pass through as reasons", async () => {
        const codes = [
            [400, "bad_value"],
            [400, "too_many"],
            [400, "bad_request"],
            [403, "not_reviewer"],
            [409, "nothing_to_write"],
            [409, "not_typed"],
            [409, "run_document_mismatch"],
            [409, "run_not_retryable"],
            [409, "nothing_to_retry"],
            [409, "run_not_writing"],
            [404, "document_unavailable"],
            [422, "nothing_changed"],
            [503, "storage_unavailable"],
        ];
        for (const [status, code] of codes) {
            const { api } = make(json({ error: code, message: "m" }, status));
            const error = await failure(api.run("r1"));
            expect([error.status, error.reason]).toEqual([status, code]);
        }
    });

    it("a rejected fetch is a network error", async () => {
        const fetchImpl = vi.fn().mockRejectedValue(new TypeError("down"));
        const api = createCampaignApi({
            fetchImpl,
            csrfToken: () => "t",
            transactionReverseUrl: () => "",
        });
        expect((await failure(api.plan("r1"))).reason).toBe("network");
    });

    it("a 200 that is not JSON is a bad_response", async () => {
        const { api } = make(new Response("<html>", { status: 200 }));
        expect((await failure(api.toDecide("r1"))).reason).toBe("bad_response");
    });
});
