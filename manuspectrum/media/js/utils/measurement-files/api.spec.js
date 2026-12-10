import { describe, expect, it, vi } from "vitest";

import Cookies from "js-cookie";

vi.mock("arches", () => ({
    default: {
        urls: {
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            analysis_fields: "/api/analysis-batches/fields",
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));

import arches from "arches";
import { ApiError, createApi, measurementUrls } from "./api";

const json = (body, status = 200) =>
    new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });

const make = (...responses) => {
    const fetchImpl = vi.fn();
    for (const r of responses) {
        if (r instanceof Error) fetchImpl.mockRejectedValueOnce(r);
        else fetchImpl.mockResolvedValueOnce(r);
    }
    const api = createApi({
        fetchImpl,
        csrfToken: () => "tok",
        transactionReverseUrl: (id) => `/transaction/${id}/reverse`,
    });
    return { api, fetchImpl };
};

const failure = async (promise) => {
    try {
        await promise;
    } catch (error) {
        return error;
    }
    throw new Error("expected a rejection");
};

describe("requests", () => {
    it("createRun posts the JSON body with the CSRF token", async () => {
        const { api, fetchImpl } = make(json({ id: "r" }, 201));
        const out = await api.createRun({
            workflowId: "w",
            documentId: "d",
            projectId: null,
            language: "fr",
        });
        expect(out).toEqual({ id: "r" });
        const [url, init] = fetchImpl.mock.calls[0];
        expect(url).toBe("/api/measurement-files/runs");
        expect(init.method).toBe("POST");
        expect(init.headers["X-CSRFToken"]).toBe("tok");
        expect(JSON.parse(init.body)).toEqual({
            workflow_id: "w",
            document_id: "d",
            project_id: null,
            language: "fr",
        });
    });

    it("urls come from the options", async () => {
        const fetchImpl = vi.fn(async () => json({}));
        const api = createApi({
            fetchImpl,
            csrfToken: () => "t",
            urls: {
                runs: "/sub/m/runs",
                codes: "/sub/m/codes",
                documents: "/sub/m/documents",
            },
        });
        await api.createRun({});
        await api.run("r1");
        await api.codes();
        await api.documents({ project: "p" });
        await api.documentStatus("d");
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            "/sub/m/runs",
            "/sub/m/runs/r1",
            "/sub/m/codes",
            "/sub/m/documents?project=p",
            "/sub/m/documents/d/status",
        ]);
    });

    it("the default urls are the ones the page publishes", () => {
        expect(
            measurementUrls({
                measurement_runs: "/r",
                measurement_codes: "/c",
                measurement_documents: "/d",
            }),
        ).toEqual({ runs: "/r", codes: "/c", documents: "/d" });
    });

    it("a page without the entries throws a named error, never a guessed path", () => {
        expect(() => measurementUrls({})).toThrow(/measurement_runs/);
        expect(() => measurementUrls(null)).toThrow(/missing/);
    });

    it("the CSRF token comes from js-cookie", async () => {
        Cookies.get.mockReturnValueOnce("from-cookie");
        const fetchImpl = vi.fn(async () => json({}));
        const api = createApi({ fetchImpl });
        await api.prepare("r1");
        expect(Cookies.get).toHaveBeenCalledWith("csrftoken");
        expect(fetchImpl.mock.calls[0][1].headers["X-CSRFToken"]).toBe(
            "from-cookie",
        );
        Cookies.get.mockReturnValueOnce(undefined);
        await api.prepare("r1");
        expect(fetchImpl.mock.calls[1][1].headers["X-CSRFToken"]).toBe("");
    });

    it("uploadFiles sends files and paths pairwise, without a query by default", async () => {
        const { api, fetchImpl } = make(json({ accepted: [], rejected: [] }));
        const a = new File(["1"], "a.csv");
        const b = new File(["2"], "b.csv");
        await api.uploadFiles("r1", [
            { file: a, path: "a/b" },
            { file: b, path: "" },
        ]);
        const [url, init] = fetchImpl.mock.calls[0];
        expect(url).toBe("/api/measurement-files/runs/r1/files");
        expect(init.body.getAll("files")).toEqual([a, b]);
        expect(init.body.getAll("paths")).toEqual(["a/b", ""]);
        expect(init.headers["Content-Type"]).toBeUndefined();
    });

    it("uploadFiles announces a lone ZIP with ?zip=1", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.uploadFiles(
            "r1",
            [{ file: new File(["z"], "x.zip"), path: "" }],
            {
                zip: true,
            },
        );
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/runs/r1/files?zip=1",
        );
    });

    it("run asks for the requested extras", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.run("r1", { with: ["limits", "status"] });
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/runs/r1?with=limits%2Cstatus",
        );
        const second = make(json({}));
        await second.api.run("r1");
        expect(second.fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/runs/r1",
        );
    });

    it("allItems follows every page and concatenates the rows", async () => {
        const { api, fetchImpl } = make(
            json({ items: [1, 2], pages: 3 }),
            json({ items: [3], pages: 3 }),
            json({ items: [4], pages: 3 }),
        );
        const rows = await api.allItems("r1", { decision: "pending" });
        expect(rows).toEqual([1, 2, 3, 4]);
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            "/api/measurement-files/runs/r1/items?decision=pending&page=1",
            "/api/measurement-files/runs/r1/items?decision=pending&page=2",
            "/api/measurement-files/runs/r1/items?decision=pending&page=3",
        ]);
    });

    it("reviewItems follows every page and keeps the first page's last action", async () => {
        const { api, fetchImpl } = make(
            json({
                items: [1],
                pages: 2,
                ready_to_write: false,
                last_action: { id: 3, journal: 2 },
            }),
            json({
                items: [2],
                pages: 2,
                ready_to_write: false,
                last_action: null,
            }),
        );
        const answer = await api.reviewItems("r1", { group: "folio" });
        expect(answer).toEqual({
            items: [1, 2],
            ready_to_write: false,
            last_action: { id: 3, journal: 2 },
        });
        expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([
            "/api/measurement-files/runs/r1/items?group=folio&page=1",
            "/api/measurement-files/runs/r1/items?group=folio&page=2",
        ]);
    });

    it("decideCause posts the cause, not ids", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.decideCause("r", "set_aside", "already_provided");
        const call = fetchImpl.mock.calls[0];
        expect(call[0]).toBe("/api/measurement-files/runs/r/decisions");
        expect(JSON.parse(call[1].body)).toEqual({
            action: "set_aside",
            cause: "already_provided",
            params: {},
        });
    });

    it("setAsideAllPending posts all_pending", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.setAsideAllPending("r");
        expect(JSON.parse(fetchImpl.mock.calls[0][1].body)).toEqual({
            action: "set_aside",
            all_pending: true,
        });
    });

    it("removeItems, selectStored, decide and the codes use the server's keys", async () => {
        const { api, fetchImpl } = make(
            json({}),
            json({}),
            json({}),
            json({}),
            json({}),
        );
        await api.removeItems("r", { itemIds: ["i"], fileIds: ["f"] });
        await api.selectStored("r", ["f"]);
        await api.decide("r", "set_code", ["i"], { code: "A" });
        await api.saveCode("A", "xrf");
        await api.deleteCode("A B");
        const calls = fetchImpl.mock.calls;
        expect(JSON.parse(calls[0][1].body)).toEqual({
            item_ids: ["i"],
            file_ids: ["f"],
        });
        expect(calls[1][0]).toBe("/api/measurement-files/runs/r/stored");
        expect(JSON.parse(calls[1][1].body)).toEqual({ file_ids: ["f"] });
        expect(calls[2][0]).toBe("/api/measurement-files/runs/r/decisions");
        expect(JSON.parse(calls[2][1].body)).toEqual({
            action: "set_code",
            item_ids: ["i"],
            params: { code: "A" },
        });
        expect(JSON.parse(calls[3][1].body)).toEqual({
            code: "A",
            family: "xrf",
        });
        expect(calls[4][0]).toBe("/api/measurement-files/codes?code=A%20B");
        expect(calls[4][1].method).toBe("DELETE");
    });

    it("documents and documentStatus pass the project", async () => {
        const { api, fetchImpl } = make(json({}), json({}));
        await api.documents({ project: "p", q: "ms 1" });
        await api.documentStatus("d", { project: "p" });
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/documents?project=p&q=ms+1",
        );
        expect(fetchImpl.mock.calls[1][0]).toBe(
            "/api/measurement-files/documents/d/status?project=p",
        );
    });

    it("documents passes the holding only when given", async () => {
        const { api, fetchImpl } = make(json({}), json({}));
        await api.documents({ holding: "any" });
        await api.documents({});
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/documents?holding=any",
        );
        expect(fetchImpl.mock.calls[1][0]).toBe(
            "/api/measurement-files/documents",
        );
    });

    it("fields reads the analysis fields route with a GET", async () => {
        const { api, fetchImpl } = make(json({ project: { graphids: ["g"] } }));
        expect(await api.fields()).toEqual({ project: { graphids: ["g"] } });
        expect(fetchImpl.mock.calls[0][0]).toBe("/api/analysis-batches/fields");
        expect(fetchImpl.mock.calls[0][1].method).toBe("GET");
    });

    it("fields rejects, without a request, when the route is not published", async () => {
        const fetchImpl = vi.fn();
        const api = createApi({
            fetchImpl,
            urls: { runs: "/r", codes: "/c", documents: "/d" },
        });
        arches.urls.analysis_fields = undefined;
        try {
            await expect(api.fields()).rejects.toThrow("analysis_fields");
        } finally {
            arches.urls.analysis_fields = "/api/analysis-batches/fields";
        }
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    it("forgetWorkflow posts to the transaction reverse URL", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.forgetWorkflow("w");
        const [url, init] = fetchImpl.mock.calls[0];
        expect(url).toBe("/transaction/w/reverse");
        expect(init.method).toBe("POST");
        expect(init.headers["X-CSRFToken"]).toBe("tok");
    });

    it("resolves a 202 with its body", async () => {
        const { api } = make(json({ state: "preparing" }, 202));
        expect(await api.prepare("r")).toEqual({ state: "preparing" });
    });
});

describe("every endpoint", () => {
    const ok = () => json({});
    const urlAndMethod = (fetchImpl) => {
        const [url, init] = fetchImpl.mock.calls[0];
        return [(init && init.method) || "GET", url];
    };
    const base = "/api/measurement-files";

    it.each([
        ["listFiles", ["r1"], "GET", `${base}/runs/r1/files`],
        ["stored", ["r1"], "GET", `${base}/runs/r1/stored`],
        ["prepare", ["r1"], "POST", `${base}/runs/r1/prepare`],
        ["causes", ["r1"], "GET", `${base}/runs/r1/causes`],
        ["decisions", ["r1"], "GET", `${base}/runs/r1/decisions`],
        ["undoDecision", ["r1"], "POST", `${base}/runs/r1/decisions/undo`],
        ["preview", ["r1", "i1"], "GET", `${base}/runs/r1/items/i1/preview`],
        ["write", ["r1"], "POST", `${base}/runs/r1/write`],
        ["retry", ["r1"], "POST", `${base}/runs/r1/retry`],
        ["stop", ["r1"], "POST", `${base}/runs/r1/stop`],
        ["undo", ["r1"], "POST", `${base}/runs/r1/undo`],
        ["codes", [], "GET", `${base}/codes`],
        ["deleteCode", ["F 2"], "DELETE", `${base}/codes?code=F%202`],
        ["saveCode", ["F2", "fors"], "POST", `${base}/codes`],
    ])("%s calls its route", async (name, args, method, url) => {
        const { api, fetchImpl } = make(ok());
        await api[name](...args);
        expect(urlAndMethod(fetchImpl)).toEqual([method, url]);
    });

    it("undoDecision sends the decision or « all » and the newest one seen", async () => {
        const { api, fetchImpl } = make(ok());
        await api.undoDecision("r1", { decision: 4, last: 9 });
        expect(JSON.parse(fetchImpl.mock.calls[0][1].body)).toEqual({
            decision: 4,
            last: 9,
        });
        const everything = make(ok());
        await everything.api.undoDecision("r1", { all: true, last: 9 });
        expect(JSON.parse(everything.fetchImpl.mock.calls[0][1].body)).toEqual({
            all: true,
            last: 9,
        });
        const plain = make(ok());
        await plain.api.undoDecision("r1");
        expect(JSON.parse(plain.fetchImpl.mock.calls[0][1].body)).toEqual({});
    });

    it("analyses and items pass their filters in the query", async () => {
        const first = make(ok());
        await first.api.analyses("r1", { q: "x 7", folio: "1r" });
        expect(first.fetchImpl.mock.calls[0][0]).toContain(
            "/runs/r1/analyses?",
        );
        expect(first.fetchImpl.mock.calls[0][0]).toContain("q=x+7");
        const second = make(json({ items: [], pages: 1 }));
        await second.api.items("r1", { chip: "ready", page: 2 });
        expect(second.fetchImpl.mock.calls[0][0]).toContain("/runs/r1/items?");
    });
});

describe("errors", () => {
    it("keeps the server's error code", async () => {
        const { api } = make(json({ error: "run_not_collecting" }, 409));
        const error = await failure(api.prepare("r"));
        expect(error).toBeInstanceOf(ApiError);
        expect(error.status).toBe(409);
        expect(error.reason).toBe("run_not_collecting");
    });

    it("a failure keeps the server message", async () => {
        const { api } = make(
            json({ error: "run_not_collecting", message: "Fermé." }, 409),
        );
        const error = await failure(api.prepare("r"));
        expect(error.reason).toBe("run_not_collecting");
        expect(error.message).toBe("Fermé.");
        const bare = await failure(
            make(json({ error: "gone_x" }, 409)).api.prepare("r"),
        );
        expect(bare.message).toBe("");
    });

    it("reads the reason and message of a route that sends no error key", async () => {
        const { api } = make(
            json(
                {
                    message: "The image server did not answer.",
                    reason: "image_service",
                },
                502,
            ),
        );
        const error = await failure(api.prepare("r"));
        expect(error.status).toBe(502);
        expect(error.reason).toBe("image_service");
        expect(error.message).toBe("The image server did not answer.");
        const both = await failure(
            make(json({ error: "a", reason: "b" }, 409)).api.prepare("r"),
        );
        expect(both.reason).toBe("a");
        const bare = await failure(
            make(json({ message: "Nope." }, 500)).api.prepare("r"),
        );
        expect(bare.reason).toBe("http_500");
    });

    it("keeps request_too_large apart from too_large", async () => {
        const { api } = make(json({ error: "request_too_large" }, 413));
        const error = await failure(api.uploadFiles("r", []));
        expect(error.reason).toBe("request_too_large");
    });

    it.each([
        ["an empty 404", () => new Response("", { status: 404 }), "gone", 404],
        [
            "a 403 page",
            () =>
                new Response("<html>", {
                    status: 403,
                    headers: { "Content-Type": "text/html" },
                }),
            "forbidden",
            403,
        ],
        [
            "a 500 page",
            () => new Response("oops", { status: 500 }),
            "http_500",
            500,
        ],
        [
            "a 2xx that is not JSON",
            () => new Response("<html>"),
            "bad_response",
            200,
        ],
    ])("%s maps to %s", async (_label, response, reason, status) => {
        const { api } = make(response());
        const error = await failure(api.run("r"));
        expect(error.reason).toBe(reason);
        expect(error.status).toBe(status);
    });

    it("maps a rejected fetch to network", async () => {
        const { api } = make(new TypeError("Failed to fetch"));
        const error = await failure(api.run("r"));
        expect(error.reason).toBe("network");
        expect(error.status).toBe(0);
    });
});

import { createCaller } from "./api";

describe("createCaller", () => {
    const callerOf = (response, options = {}) => {
        const fetchImpl = vi.fn().mockResolvedValue(response);
        const call = createCaller({
            fetchImpl,
            csrfToken: () => "tok",
            ...options,
        });
        return { call, fetchImpl };
    };

    it("sends JSON with the CSRF header on a write and parses the answer", async () => {
        const { call, fetchImpl } = callerOf(json({ ok: 1 }));
        expect(await call("/x", { method: "POST", json: { a: 1 } })).toEqual({
            ok: 1,
        });
        const [url, init] = fetchImpl.mock.calls[0];
        expect(url).toBe("/x");
        expect(init.headers["X-CSRFToken"]).toBe("tok");
        expect(init.body).toBe('{"a":1}');
        expect(init.credentials).toBe("same-origin");
    });

    it("throws the server's code, and keeps today's bad_response on an empty 2xx by default", async () => {
        const { call } = callerOf(json({ error: "busy" }, 409));
        expect((await failure(call("/x"))).reason).toBe("busy");
        const empty = callerOf(new Response("", { status: 200 })).call;
        expect((await failure(empty("/x"))).reason).toBe("bad_response");
        const noContent = callerOf(new Response(null, { status: 204 })).call;
        expect((await failure(noContent("/x"))).reason).toBe("bad_response");
    });

    it("resolves null on a 204 or an empty 2xx body with allowEmpty, and still refuses a non-JSON body", async () => {
        const options = { allowEmpty: true };
        const none = callerOf(new Response(null, { status: 204 }), options);
        expect(await none.call("/x")).toBeNull();
        const blank = callerOf(new Response("", { status: 200 }), options);
        expect(await blank.call("/x")).toBeNull();
        const html = callerOf(new Response("<html>"), options);
        expect((await failure(html.call("/x"))).reason).toBe("bad_response");
    });
});

describe("uploadFiles alone", () => {
    it("announces a lone large file with ?alone=1", async () => {
        const { api, fetchImpl } = make(json({}));
        await api.uploadFiles(
            "r1",
            [{ file: new File(["i"], "x.tif"), path: "" }],
            { alone: true },
        );
        expect(fetchImpl.mock.calls[0][0]).toBe(
            "/api/measurement-files/runs/r1/files?alone=1",
        );
    });
});

describe("uploadFiles with progress", () => {
    const fakeXhr = (outcome = {}) => {
        const xhr = {
            headers: {},
            upload: {},
            open: vi.fn(),
            setRequestHeader: vi.fn((k, v) => {
                xhr.headers[k] = v;
            }),
            send: vi.fn(() => {
                xhr.upload.onprogress({
                    lengthComputable: true,
                    loaded: 5,
                    total: 10,
                });
                if (outcome.fail) xhr.onerror();
                else {
                    xhr.status = outcome.status || 200;
                    xhr.responseText =
                        outcome.text ?? JSON.stringify({ accepted: [] });
                    xhr.onload();
                }
            }),
        };
        return xhr;
    };
    const build = (xhr) =>
        createApi({
            fetchImpl: vi.fn(),
            xhrFactory: () => xhr,
            csrfToken: () => "tok",
            transactionReverseUrl: () => "",
        });
    const files = [{ file: new File(["1"], "a.csv"), path: "d" }];

    it("sends the same request through XMLHttpRequest and reports the bytes", async () => {
        const xhr = fakeXhr();
        const api = build(xhr);
        const seen = [];
        const out = await api.uploadFiles("r1", files, {
            alone: true,
            onProgress: (p) => seen.push(p),
        });
        expect(out).toEqual({ accepted: [] });
        expect(xhr.open).toHaveBeenCalledWith(
            "POST",
            "/api/measurement-files/runs/r1/files?alone=1",
        );
        expect(xhr.headers).toEqual({
            Accept: "application/json",
            "X-CSRFToken": "tok",
        });
        const body = xhr.send.mock.calls[0][0];
        expect(body.getAll("paths")).toEqual(["d"]);
        expect(seen).toEqual([{ loaded: 5, total: 10 }]);
    });

    it("keeps the server's refusal as an ApiError", async () => {
        const xhr = fakeXhr({
            status: 413,
            text: JSON.stringify({ error: "request_too_large" }),
        });
        const error = await failure(
            build(xhr).uploadFiles("r1", files, { onProgress: () => {} }),
        );
        expect(error).toMatchObject({
            status: 413,
            reason: "request_too_large",
        });
    });

    it("maps a transport failure to network", async () => {
        const xhr = fakeXhr({ fail: true });
        const error = await failure(
            build(xhr).uploadFiles("r1", files, { onProgress: () => {} }),
        );
        expect(error).toMatchObject({ status: 0, reason: "network" });
    });
});
