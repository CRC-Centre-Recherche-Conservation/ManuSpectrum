const BASE = "/api/measurement-files";

export class ApiError extends Error {
    constructor(status, reason, message = "") {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.reason = reason;
    }
}

export const readCsrfCookie = () => {
    const match = /(?:^|;\s*)csrftoken=([^;]*)/.exec(document.cookie || "");
    return match ? decodeURIComponent(match[1]) : "";
};

const query = (params = {}) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null && value !== "") {
            search.set(key, value);
        }
    }
    const text = search.toString();
    return text ? `?${text}` : "";
};

const parse = (text) => {
    try {
        return { body: JSON.parse(text) };
    } catch {
        return null;
    }
};

const failure = (status, text) => {
    const parsed = parse(text);
    const code = parsed && parsed.body && parsed.body.error;
    if (typeof code === "string" && code) {
        const message = parsed.body.message;
        return new ApiError(
            status,
            code,
            typeof message === "string" ? message : "",
        );
    }
    if (status === 404) return new ApiError(status, "gone");
    if (status === 403) return new ApiError(status, "forbidden");
    return new ApiError(status, `http_${status}`);
};

/**
 * Client of `/api/measurement-files/`. Every method resolves to the parsed
 * body (200 and 202 alike: `state` tells them apart) or throws `ApiError`
 * whose `reason` is the server's `error` code and `message` its text in the
 * run's language (empty when absent), else `gone` (404), `forbidden`
 * (403), `network` (fetch rejected), `bad_response` (2xx that is not JSON) or
 * `http_<status>`. No rule lives here beyond the wire format.
 */
export const createApi = ({
    fetchImpl = (...args) => window.fetch(...args),
    csrfToken = readCsrfCookie,
    transactionReverseUrl,
}) => {
    const call = async (url, { method = "GET", json, form } = {}) => {
        const headers = { Accept: "application/json" };
        let body;
        if (method !== "GET") headers["X-CSRFToken"] = csrfToken();
        if (json !== undefined) {
            headers["Content-Type"] = "application/json";
            body = JSON.stringify(json);
        } else if (form) {
            body = form;
        }
        let response;
        let text;
        try {
            response = await fetchImpl(url, {
                method,
                headers,
                body,
                credentials: "same-origin",
            });
            text = await response.text();
        } catch {
            throw new ApiError(0, "network");
        }
        if (!response.ok) throw failure(response.status, text);
        const parsed = parse(text);
        if (!parsed) throw new ApiError(response.status, "bad_response");
        return parsed.body;
    };

    const run = (runId, suffix = "") => `${BASE}/runs/${runId}${suffix}`;
    const get = (url) => call(url);
    const post = (url, json = {}) => call(url, { method: "POST", json });

    const items = (runId, params) => get(run(runId, `/items${query(params)}`));

    const everyPage = async (runId, params) => {
        const first = await items(runId, { ...params, page: 1 });
        const rows = [...first.items];
        for (let page = 2; page <= (first.pages || 1); page += 1) {
            rows.push(...(await items(runId, { ...params, page })).items);
        }
        return { first, items: rows };
    };

    return {
        createRun: ({ workflowId, documentId, projectId, language }) =>
            post(`${BASE}/runs`, {
                workflow_id: workflowId,
                document_id: documentId,
                project_id: projectId,
                language,
            }),
        run: (runId, { with: extras = [] } = {}) =>
            get(run(runId, query({ with: extras.join(",") }))),
        listFiles: (runId) => get(run(runId, "/files")),
        uploadFiles: (runId, entries, { zip = false } = {}) => {
            const form = new FormData();
            for (const { file, path } of entries) {
                form.append("files", file);
                form.append("paths", path || "");
            }
            return call(run(runId, `/files${zip ? "?zip=1" : ""}`), {
                method: "POST",
                form,
            });
        },
        removeItems: (runId, { itemIds = [], fileIds = [] } = {}) =>
            post(run(runId, "/remove"), {
                item_ids: itemIds,
                file_ids: fileIds,
            }),
        stored: (runId) => get(run(runId, "/stored")),
        selectStored: (runId, fileIds) =>
            post(run(runId, "/stored"), { file_ids: fileIds }),
        prepare: (runId) => post(run(runId, "/prepare")),

        items,
        allItems: async (runId, params = {}) =>
            (await everyPage(runId, params)).items,
        reviewItems: async (runId, params = {}) => {
            const all = await everyPage(runId, params);
            return {
                items: all.items,
                ready_to_write: all.first.ready_to_write,
                last_action: all.first.last_action ?? null,
            };
        },
        causes: (runId) => get(run(runId, "/causes")),
        analyses: (runId, params = {}) =>
            get(run(runId, `/analyses${query(params)}`)),
        decide: (runId, action, itemIds, params = {}) =>
            post(run(runId, "/decisions"), {
                action,
                item_ids: itemIds,
                params,
            }),
        decideCause: (runId, action, cause, params = {}) =>
            post(run(runId, "/decisions"), { action, cause, params }),
        setAsideAllPending: (runId) =>
            post(run(runId, "/decisions"), {
                action: "set_aside",
                all_pending: true,
            }),
        undoDecision: (runId) => post(run(runId, "/decisions/undo")),
        preview: (runId, itemId) => get(run(runId, `/items/${itemId}/preview`)),

        write: (runId) => post(run(runId, "/write")),
        retry: (runId) => post(run(runId, "/retry")),
        stop: (runId) => post(run(runId, "/stop")),
        undo: (runId) => post(run(runId, "/undo")),

        codes: () => get(`${BASE}/codes`),
        saveCode: (code, family) => post(`${BASE}/codes`, { code, family }),
        deleteCode: (code) =>
            call(`${BASE}/codes?code=${encodeURIComponent(code)}`, {
                method: "DELETE",
            }),
        documents: ({ project, q } = {}) =>
            get(`${BASE}/documents${query({ project, q })}`),
        documentStatus: (documentId, { project } = {}) =>
            get(`${BASE}/documents/${documentId}/status${query({ project })}`),

        forgetWorkflow: (workflowId) => post(transactionReverseUrl(workflowId)),
    };
};
